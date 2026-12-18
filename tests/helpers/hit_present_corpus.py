"""HIT_PRESENT's structure corpus (native App layer Stage 9+10, Task 0, R9;
spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §7.2
D5 and §9 R9).

REPLAY ONLY since Stage 9+10 Task D6: the Python this recorded is
deleted, so its ``--record`` entry point went with it (as Stage 8's
end did); the vector file is the contract, never re-recorded.

Track D5 makes HIT_PRESENT's delivery native, calling back into Python
only at today's callouts (``_play_audio`` on an audio edge,
``_emit_smoke`` on a passing smoke roll, ``hull_breakup.after_wear``,
``part_severance.record_hit``, ``dev_mode.log_swallowed``). This records
today's ``hit_feedback.dispatch`` over a corpus of hits (:data:`CASES`),
each delivered the way a hit is (HIT_PRESENT posted with
``_dauntless_host.combat_effect_post``, then the tick boundary).

P IS SCRIPTED (decision 3: P is re-sequenced by D1, so no P value is ever
recorded). P's draws are scripted with :class:`ScriptedP`'s values (since D1
through native P's test-only script, ``contract_vectors.install_p_log``), which
answers each draw from a fixed cycle of ints :data:`P_VALUES` mapped into the
method's range. THE MAPPING IS THE CONTRACT D1's test-only ``script()`` must
implement (spec §7.2 D1), for value `v`:

* ``randrange(n)`` (``rand(n)``) -> ``v % n``; ``randrange(a, b[, s])`` ->
  ``a + (v % len(range(a, b, s))) * s``;
* ``random()`` -> ``(v % 1000) / 1000.0``; ``uniform(a, b)`` -> ``a + (b - a)
  * random-mapped(v)``; ``gauss(mu, sigma)`` -> ``mu + sigma * ((v % 1000)
  / 500.0 - 1.0)``.

Every P draw is also recorded as an event (``contract_vectors.p_event``:
``["P", method, args]``, the one format D1's native draw log reproduces),
never its value.

THE INSTANCES ARE REAL (review C2): the renderer comes up headless and each
ship with an instance gets a placed stock Galaxy hull
(``tests/helpers/headless_models.py``); ``T`` holds a DESTROYED instance (a
stale id: no body frame). Instances are recorded by label (``I0``, ... in
placement order), never by id. The spies call the REAL ``host_io`` bodies
and record arguments and results.

THE LOG, per hit, in order: ``["hit", index, time, inputs]`` (floats by
hex), then every spied call: ``shield_hit``, ``hit_vfx``
(``hit_vfx.spawn``'s arguments), ``world_to_body`` (and its result),
``damage_decal_add``, ``hull_damage_add`` / ``hull_damage_add_body``
(through ``hull_wear``), the callouts ``play_audio`` / ``emit_smoke`` /
``after_wear`` / ``record_hit`` (stubs: nothing past the callout runs),
``swallowed``, P events; then ``["camera", energy]``. ``("drain", t)`` runs
``hull_wear.drain`` at game time `t`.

WHAT A PORT CHANGES: the spies (:func:`install`), the delivery
(:func:`deliver`) and the eligibility (:func:`set_eligible`). D5's native
HIT_PRESENT captures its callouts at install time, so :func:`install` must
then re-install the native callouts (``_play_audio``, ``_emit_smoke``,
``after_wear``, ``record_hit``, ``log_swallowed``) with its stubs for the run
and restore them after, observe the rest through D5's native presentation
observer, and the P events through D1's draw log; the rows must not change.

SINCE CHECKPOINT A SWEEP A2: ``after_wear`` and ``record_hit`` are C
bodies (native/src/host/breakup_native.h), so their rows come from the
part check's TEST-ONLY observers, which stand in for those bodies at
HIT_PRESENT's calls (tests/helpers/part_check.py); the rows are unchanged.
"""
from __future__ import annotations

import contextlib

from tests.helpers import contract_vectors as cv
from tests.helpers import effect_operands

FORMAT = 1

#: The scripted P cycle (ScriptedP).
P_VALUES = (7, 2, 9, 0, 5, 3, 8, 1, 6, 4, 11, 13, 1000, 250, 999, 17)


class ScriptedP:
    """The scripted P (module docstring): its ``values`` go to native P's
    test-only script, whose mapping is this class's (D1); the methods stay
    as the mapping's reference."""

    def __init__(self, values=P_VALUES):
        self.values = tuple(values)
        self.i = 0

    def _next(self):
        v = self.values[self.i % len(self.values)]
        self.i += 1
        return v

    def seed(self, *a, **k):
        self.i = 0

    def randrange(self, start, stop=None, step=1):
        v = self._next()
        if stop is None:
            return v % int(start)
        r = range(start, stop, step)
        return r[v % len(r)]

    def random(self):
        return (self._next() % 1000) / 1000.0

    def uniform(self, a, b):
        return a + (b - a) * self.random()

    def gauss(self, mu, sigma):
        return mu + sigma * ((self._next() % 1000) / 500.0 - 1.0)


#: The ships: label -> (instance: "model" / "stale" / None, player,
#: eligible, rock).
SHIPS = {
    "P": ("model", True, True, False),      # the player
    "E": ("model", False, True, False),     # eligible enemy
    "F": ("model", False, False, False),    # not eligible
    "N": (None, False, True, False),        # no render instance
    "T": ("stale", False, True, False),     # a destroyed instance
    "R": ("model", False, True, True),      # a rock
}


def set_eligible(w, labels) -> None:
    """The eligible ships: the stored id set AND their rows' obj_eligible,
    as K4's verdict marks them (the K4 driver's marks, C since T20 slice
    20-I2b: its TEST-ONLY test_k4_mark; D5 reads the row, A1 concern 3).
    damage_eligibility.reset() clears both."""
    import _dauntless_host as _h
    from engine.appc import damage_eligibility
    from engine.appc import native_combat as nc
    ships = [w.ships[lb] for lb in labels]
    damage_eligibility.set_current(id(s) for s in ships)
    _h.test_k4_mark([nc._h.handle_of(s) for s in ships])


@contextlib.contextmanager
def world(mp):
    """The corpus' World (real ships, real hulls), the player P, the
    eligible ships marked, the clock pinned at 0; nothing spied (no
    :func:`install`). The pins' world (tests/unit/test_hit_present_native.py,
    tests/unit/test_part_check_seams.py)."""
    import App
    from engine.core.game import Game, _set_current_game
    from tests.helpers import game_clock
    from tests.helpers.headless_models import Models
    _reset()
    App.g_kSetManager._sets.clear()
    try:
        with Models(mp) as models:
            w = World(mp, models)
            w.raise_after_wear = False
            game = Game()
            game.SetPlayer(w.ships["P"])
            _set_current_game(game)
            set_eligible(w, [lb for lb, v in SHIPS.items() if v[2]])
            game_clock.pin(mp, 0.0)
            yield w
    finally:
        _reset()
        _set_current_game(None)
        App.g_kSetManager._sets.clear()


def deliver(w, inputs) -> None:
    """One hit, as combat.apply_hit hands it over: HIT_PRESENT queued and
    delivered at the boundary (D5: the native body reads the ship row's
    obj_iid, written by the session map's door; no map handover)."""
    import _dauntless_host as _h
    from engine.appc import effect_queue as eq
    _h.combat_effect_post(eq.HIT_PRESENT,
                          *effect_operands.hit_present_operands(**inputs))
    eq.boundary()


class World:
    def __init__(self, mp, models):
        import App
        from tests.helpers import fake_instances
        self.mp = mp
        self.models = models
        self.log = []
        self.labels = cv.Labels()
        self.ships = {}
        self.iid_labels = {}
        pset = App.SetClass_Create()
        pset.SetName("H")
        App.g_kSetManager._sets["H"] = pset
        mapping = {}
        for n, (label, (inst, _player, _elig, rock)) in enumerate(
                SHIPS.items()):
            ship = self._ship(label, n, rock)
            pset.AddObjectToSet(ship, label)
            if inst == "model":
                mapping[ship] = self._label_iid(models.place(ship, "galaxy"))
            elif inst == "stale":
                mapping[ship] = self._label_iid(models.stale())
        self.instances = fake_instances.make(mapping)
        self.sources = {}
        for k in range(2):
            src = self._ship("Src%d" % k, 10 + k, False)
            pset.AddObjectToSet(src, "Src%d" % k)
            self.sources["Src%d" % k] = src

    def _label_iid(self, iid):
        self.iid_labels[(iid.index, iid.generation)] = "I%d" % len(
            self.iid_labels)
        return iid

    def iid(self, iid):
        if iid is None:
            return None
        return self.iid_labels.get((iid.index, iid.generation), "<iid>")

    def _ship(self, label, n, rock):
        from tests.helpers.sdk_ai_world import _equipped_ship
        ship = _equipped_ship(20.0 * n, -3.0 * n)
        ship.SetName(label)
        if rock:
            from engine.rocks.rock import become_rock
            # The rock flag (is_rock, which D5's body reads), then BECOME,
            # as RockClass_Create does.
            become_rock(ship)
        self.labels._by_id[id(ship)] = label
        self.labels._held.append(ship)
        self.ships[label] = ship
        return ship

    def row(self, *items):
        self.log.append([cv.norm(x, self.labels) for x in items])


def install(w):
    """The spies and stubs, retargeted by D5 (module docstring). The native
    body looks its Python callouts up on their modules at the call, so those
    are stubbed where they live (``_play_audio``, ``_emit_smoke``); the part
    check and the severance (``hull_breakup.after_wear``,
    ``part_severance.record_hit``) at their TEST-ONLY observers in place of
    the C bodies, and at their module patches for a Python caller
    (tests/helpers/part_check.py, checkpoint A sweep A2); its swallow
    is seen at the C log's observer (tests/helpers/swallow_observer.py,
    OVR-1 slice 4f); everything else it does is observed through
    the TEST-ONLY presentation observer (native/src/host/
    presentation_observer.h), rebuilt into the rows the deleted host_io /
    hit_vfx spies logged (their arguments as the Python passed them: hit_vfx
    points as TGPoint3s, the rest as tuples); P through D1's draw log."""
    from engine.appc import hit_feedback, hull_hit_smoke
    from engine.appc.math import TGPoint3
    from tests.helpers import part_check, presentation_observer, swallow_observer
    mp = w.mp

    def pt(v):
        return None if v is None else TGPoint3(*v)

    def on(kind, *a):
        if kind == "hit_shield":
            iid, point, _rel, rgba, intensity, radius = a
            w.row("shield_hit", w.iid(iid), point, rgba, intensity, radius)
        elif kind == "world_to_body":
            iid, point, normal, out = a
            w.row("world_to_body", w.iid(iid), point, normal, out)
        elif kind == "damage_decal_add":
            (iid, point, normal, radius, intensity, wclass, t, tangent,
             dent) = a
            w.row("damage_decal_add", w.iid(iid), point, normal, radius,
                  intensity, wclass, t,
                  sorted({"world_tangent": tangent, "dent": dent}.items()))
        elif kind in ("hull_damage_add", "hull_damage_add_body"):
            iid, point, normal, radius, wear, surface = a
            w.row(kind, w.iid(iid), point, normal, radius, wear, surface, [])
        elif kind == "hit_vfx":
            (position, normal, severity, iid, body_point, body_normal,
             weapon_kind, spark_count, pSet) = a
            w.row("hit_vfx", pt(position), pt(normal), int(severity),
                  w.iid(iid), body_point, body_normal, weapon_kind,
                  spark_count, None if pSet is None else pSet.GetName())
    presentation_observer.add(mp, on)
    mp.setattr(hit_feedback, "_play_audio",
               lambda severity, point, weapon_type=None: w.row(
                   "play_audio", int(severity), point, weapon_type))
    mp.setattr(hull_hit_smoke, "_emit_smoke",
               lambda ship, bp, bn: w.row("emit_smoke", w.labels.get(ship),
                                          bp, bn))

    def after_wear(ship, iid, ship_instances=None, now=None):
        w.row("after_wear", w.labels.get(ship), w.iid(iid))
        if w.raise_after_wear:
            raise RuntimeError("armed after_wear")
    part_check.after_wear(mp, after_wear)
    part_check.record_hit(mp,
                          lambda ship, iid, bp, absorbed: w.row(
                              "record_hit", w.labels.get(ship), w.iid(iid), bp,
                              absorbed))
    # Every swallow, Python's and native code's (the C log's TEST-ONLY
    # observer, dev_log.h: native code calls it directly, OVR-1 slice 4f):
    # the row, then the log.
    swallow_observer.observe(
        mp, lambda context, exc: w.row(
            "swallowed", context,
            None if exc is None else type(exc).__name__))
    cv.install_p_log(mp, w.log, ScriptedP())


def _reset():
    from engine.appc import (hit_feedback, hull_hit_smoke, hull_wear,
                             camera_shake, damage_eligibility, effect_queue)
    hit_feedback.reset_audio_throttle()
    hit_feedback.reset_decal_throttle()
    hull_hit_smoke.reset()
    hull_wear.reset()
    camera_shake.reset()
    damage_eligibility.reset()
    effect_queue.reset()


def _pt(t):
    from engine.appc.math import TGPoint3
    return None if t is None else TGPoint3(*t)


def inputs_of(w, h) -> dict:
    """A corpus hit's dispatch inputs (objects resolved)."""
    ship = w.ships[h["ship"]]
    loc = ship.GetWorldLocation()
    sub = h.get("subsystem")
    subsystem = None
    if sub == "hull":
        subsystem = ship.GetHull()
    elif sub == "sensors":
        subsystem = ship.GetSensorSubsystem()
    # The hit point is given relative to the struck ship (near its hull).
    point = _pt(tuple(c + o for c, o in zip(h["point"],
                                            (loc.x, loc.y, loc.z))))
    return dict(
        ship=ship, source=w.sources.get(h.get("source")), point=point,
        normal=_pt(h.get("normal")), damage=h["damage"], subsystem=subsystem,
        absorbed_shields=h["shields"], absorbed_subsystem=h["sub"],
        absorbed_hull=h["hull"], sub_transition=h.get("transition"),
        has_instances=h.get("has_instances", True),
        weapon_type=h.get("weapon"), radius=h.get("radius", 0.15),
        persist_decal=h.get("persist", True),
        allow_structural_wear=h.get("structural", True),
        shield_point=(point if h.get("shield_point") == "point"
                      else _pt(None if h.get("shield_point") is None else
                               tuple(c + o for c, o in zip(
                                   h["shield_point"],
                                   (loc.x, loc.y, loc.z))))),
        tangent=_pt(h.get("tangent")), decal_radius=h.get("decal_radius"),
        decal_dent=h.get("dent", 0.0), single_impact=h.get("single", False),
        shield_radius=h.get("shield_radius"))


def run(mp, steps) -> list:
    import App
    import _dauntless_host as _h
    from engine.core.game import Game, _set_current_game
    from tests.helpers import game_clock
    from tests.helpers.headless_models import Models
    from engine.appc import camera_shake, hull_wear
    _reset()
    App.g_kSetManager._sets.clear()
    try:
        with Models(mp) as models:
            w = World(mp, models)
            w.raise_after_wear = False
            install(w)
            game = Game()
            game.SetPlayer(w.ships["P"])
            _set_current_game(game)
            set_eligible(w, [lb for lb, v in SHIPS.items() if v[2]])
            game_clock.pin(mp, 0.0)
            for k, step in enumerate(steps):
                kind = step[0]
                if kind == "hit":
                    _, t, h = step
                    game_clock.set_time(t)
                    w.log.append(["hit", k, cv.hexf(t), cv.hexify(h)])
                    deliver(w, inputs_of(w, h))
                    w.log.append(["camera",
                                  cv.hexf(_h.camera_shake_energy())])
                elif kind == "drain":
                    game_clock.set_time(step[1])
                    w.log.append(["drain", k, cv.hexf(step[1])])
                    hull_wear.drain()
                elif kind == "raise_after_wear":
                    w.raise_after_wear = step[1]
                else:
                    raise ValueError(step)
            _reset()
    finally:
        _reset()
        _set_current_game(None)
        App.g_kSetManager._sets.clear()
    return cv.canon(w.log)


# ── the corpus ───────────────────────────────────────────────────────────────

#: The hit shapes: name -> (shields, subsystem, hull, transition, subsystem,
#: damage).
SHAPES = {
    "shield": (50.0, 0.0, 0.0, None, None, 50.0),
    "leak": (1.0, 0.0, 60.0, None, "hull", 61.0),
    "hull": (10.0, 0.0, 40.0, None, "hull", 50.0),
    "hull_big": (0.0, 0.0, 120.0, None, "hull", 120.0),
    "critical": (5.0, 30.0, 20.0, "destroyed", "sensors", 55.0),
    "disabled": (0.0, 10.0, 90.0, "disabled", "sensors", 100.0),
    "hull_transition": (0.0, 0.0, 30.0, "destroyed", "hull", 30.0),
}
WEAPONS = (("phaser", True), ("phaser", False), ("torpedo", True),
           ("collision", True), (None, True))


def _hit(ship, shape, weapon, structural=True, **kw):
    s, sub, hull, trans, subsys, dmg = SHAPES[shape]
    h = {"ship": ship, "shields": s, "sub": sub, "hull": hull,
         "transition": trans, "subsystem": subsys, "damage": dmg,
         "weapon": weapon, "structural": structural,
         "point": kw.pop("point", (1.0, 2.0, 0.5)),
         "normal": kw.pop("normal", (0.0, 0.6, 0.8)),
         "source": kw.pop("source", "Src0")}
    h.update(kw)
    return h


def _matrix():
    """Every ship x shape x weapon once, 0.3 s apart (no throttle carries
    over between different ships; the same ship's edges are spaced)."""
    steps, t = [], 0.0
    for ship in SHIPS:
        for shape in SHAPES:
            for weapon, structural in WEAPONS:
                t += 0.3
                steps.append(("hit", t, _hit(ship, shape, weapon,
                                             structural)))
    return steps


def _repeats():
    """Every throttle: a phaser beam's ticks on one ship from two sources
    (smoke keyed per pair, 0.5 s), audio edge (0.15 s gap), the decal
    throttle (0.2 s) and the wear accumulate / flush / merge, then a drain;
    torpedo hits on the player close together (camera kicks add up)."""
    steps, t = [], 0.0
    for k in range(18):
        t += 0.05
        src = "Src%d" % (k % 2)
        far = (k // 6) * 3.0
        steps.append(("hit", t, _hit("E", "hull", "phaser", source=src,
                                     point=(1.0 + far, 2.0, 0.5))))
    steps.append(("drain", t + 0.1))
    steps.append(("drain", t + 0.3))
    for k in range(6):
        t += 0.12 if k % 2 else 0.25
        steps.append(("hit", t, _hit("P", "hull_big", "torpedo")))
    for k in range(5):
        t += 0.1
        steps.append(("hit", t, _hit("R", "critical", "phaser")))
    return steps


def _edges():
    """The rarer inputs: no normal, no instances map, persist_decal off, a
    collision scuff (tangent, decal radius, dent 1 / 0, single impact), a
    shield point apart from the hit point and the same object, a shield
    radius, zero damage, a raising after_wear (swallowed)."""
    t = 0.0
    out = []

    def add(h, dt=0.4):
        nonlocal t
        t += dt
        out.append(("hit", t, h))
    add(_hit("E", "hull", "torpedo", normal=None))
    add(_hit("E", "hull", "torpedo", has_instances=False))
    add(_hit("E", "hull_big", "torpedo", persist=False))
    add(_hit("P", "hull_big", "collision", tangent=(0.0, 1.0, 0.0),
             decal_radius=0.6, dent=1.0, single=True))
    add(_hit("P", "hull_big", "collision", tangent=(1.0, 0.0, 0.0),
             decal_radius=0.4, dent=0.0))
    add(_hit("E", "shield", "torpedo", shield_point=(1.5, 2.5, 0.0),
             shield_radius=0.9))
    add(_hit("E", "leak", "phaser", shield_point="point"))
    add(_hit("F", "shield", "collision", single=True))
    sh = dict(_hit("E", "hull", "torpedo"))
    sh["damage"] = 0.0
    add(sh)
    out.append(("raise_after_wear", True))
    add(_hit("E", "hull_big", "torpedo"))
    add(_hit("P", "hull", "phaser"), 0.25)
    out.append(("drain", t + 0.5))
    out.append(("raise_after_wear", False))
    return out


def _audio_edge():
    """The audio edge's boundary: a gap of EXACTLY 0.15 s (an edge, `>=`:
    0.15 - 0.0 is the double 0.15; only near 0 can a game time make that
    gap exact) then one just under it, on one ship and severity."""
    under = 0.15 + 0.1499999999999999
    assert 0.15 - 0.0 == 0.15 and under - 0.15 < 0.15
    return [("hit", 0.0, _hit("F", "hull", "torpedo")),
            ("hit", 0.15, _hit("F", "hull", "torpedo")),
            ("hit", under, _hit("F", "hull", "torpedo"))]


CASES = {"matrix": _matrix(), "repeats": _repeats(), "edges": _edges(),
         "audio_edge": _audio_edge()}
