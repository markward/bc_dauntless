"""K2's resting contacts' recorder (native App layer Stage 9+10, Task 0,
R11; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§8 and §9 R11).

Track E presents K2's UNSHIELDED resting contacts natively too (today the
drain hands them back to Python: ``native_combat._k2_present_batch`` ->
``host_loop._phaser_contact`` -> ``hit_feedback.beam_contact`` ->
``_hull_impact_visual``). This records today's rests over scripted scenes
(:data:`CASES`), built directly from objects, no mission: a Galaxy and a
Vor'cha (stock hardpoints) and, in one case, a rock, in one registered set;
banks lit by hand at their target every tick (beams on, no dwell: every
contact rests), weapons charged by ``oracle_k0.step_every_weapon``, and one
whole combat step a tick (``host_loop._advance_combat`` in the effect
queue's scope). The render instances are REAL (review C2 / I6): the
renderer comes up headless and the stock hulls are placed
(``tests/helpers/headless_models.py``), so K2's mesh trace gives a rest a
real impact normal and ``world_to_body`` a real body anchor.

ONLY SIDE-INDEPENDENT OBSERVATIONS (controller ruling C1): which side
presents a rest (the drain natively, or Python) is not recorded. Per tick:
every presentation OUTPUT in order (``shield``: a shield splash, the drain's
native one and Python's alike; ``hit_vfx``; ``world_to_body`` and its
result), then ``["rests", tick, [[bank, target], ...], presented, gone]``:
the rests presented this tick (their inputs), their number (whichever side)
and how many were skipped as gone. All of it is defined in ONE function,
:func:`observe`: E1 retargets exactly that function to a native readback
(the presentation observer), producing the same rows.
"""
from __future__ import annotations

import math

from tests.helpers import contract_vectors as cv

FORMAT = 1
DT = 1.0 / 60.0

#: (name, hardpoint, (x, y, z), yaw) of the fleet.
FLEET = (("Galaxy", "galaxy", (0.0, 0.0, 0.0), 0.0),
         ("Vorcha", "vorcha", (20.0, 260.0, 15.0), math.pi))


def _load_hardpoint(ship, name):
    import importlib
    import sys
    import App
    mod_name = "ships.Hardpoints." + name
    App.g_kModelPropertyManager.ClearLocalTemplates()
    if mod_name in sys.modules:
        importlib.reload(sys.modules[mod_name])
    else:
        importlib.import_module(mod_name)
    sys.modules[mod_name].LoadPropertySet(ship.GetPropertySet())
    ship.SetupProperties()


def _banks_in_arc(ship, target):
    from engine.appc import weapon_subsystems as ws
    sys_ = ship.GetPhaserSystem()
    banks = [sys_.GetWeapon(i) for i in range(sys_.GetNumWeapons())]
    return [b for b in banks if ws._emitter_in_arc(
        b, ship, ws._resolve_bank_aim_world(b, target))]


def _hx(v):
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v.hex()
    if hasattr(v, "x"):
        return [float(v.x).hex(), float(v.y).hex(), float(v.z).hex()]
    if isinstance(v, (tuple, list)):
        return [_hx(x) for x in v]
    return "<%s>" % type(v).__name__


class World:
    def __init__(self, mp, case, models):
        import App
        import _dauntless_host as _h
        from engine.appc import native_combat as nc
        from engine.appc.math import TGMatrix3
        from tests.helpers import fake_instances, game_clock
        nc.reset()
        nc.configure({})
        self.mp = mp
        self.trace = []
        self.n = 0
        self.clock = game_clock.pin(mp, 100.0)
        self.set = App.SetClass_Create()
        self.tag = "k2rest"
        App.g_kSetManager.AddSet(self.set, self.tag)
        self.ships = {}
        self.labels = {}
        for name, hp, at, yaw in FLEET:
            ship = App.ShipClass_Create(name)
            _load_hardpoint(ship, hp)
            ship.SetTranslateXYZ(*at)
            m = TGMatrix3()
            m.MakeZRotation(yaw)
            ship.SetMatrixRotation(m)
            self.set.AddObjectToSet(ship, name)
            self.ships[name] = ship
            self.labels[id(ship)] = name
            phasers = ship.GetPhaserSystem()
            if phasers is not None:
                phasers.TurnOn()
        if case.get("rock"):
            from tests.helpers.rocks import make_major_rock
            rock = make_major_rock(self.set, "Rock", at=(-15.0, 240.0, 0.0),
                                   radius_gu=3.0)
            self.ships["Rock"] = rock
            self.labels[id(rock)] = "Rock"
        g = self.ships["Galaxy"].GetPhaserSystem()
        for i in range(g.GetNumWeapons()):
            b = g.GetWeapon(i)
            self.labels[id(b)] = "Galaxy/" + b.GetName()
        self.labels[id(g)] = "Galaxy/" + g.GetName()
        mp.setattr(App, "Game_GetCurrentPlayer",
                   lambda p=self.ships["Galaxy"]: p)
        self.order = list(self.ships.values())
        self.models = models
        self.iid_labels = {}
        mapping = {}
        for name in case.get("instances", ()):
            hull = {"Galaxy": "galaxy", "Vorcha": "vorcha"}.get(name,
                                                               "vorcha")
            iid = models.place(self.ships[name], hull)
            self.iid_labels[(iid.index, iid.generation)] = name
            mapping[self.ships[name]] = iid
        self.instances = fake_instances.make(mapping)
        if case.get("max_damage"):
            g = self.ships["Galaxy"].GetPhaserSystem()
            for i in range(g.GetNumWeapons()):
                g.GetWeapon(i)._max_damage = float(case["max_damage"])
        target = self.ships[case.get("target", "Vorcha")]
        self.target = target
        self.lit = _banks_in_arc(self.ships["Galaxy"], target)

    def label(self, obj):
        if obj is None:
            return None
        return self.labels.get(id(obj), "<%s>" % type(obj).__name__)

    def iid(self, iid):
        """An instance by its ship's name; None as is."""
        if iid is None:
            return None
        return self.iid_labels.get((iid.index, iid.generation), "<iid>")

    def close(self):
        import App
        App.g_kSetManager.DeleteSet(self.tag)
        App.g_kModelPropertyManager.ClearLocalTemplates()

    def light(self):
        for bank in self.lit:
            bank._target = self.target
            bank._firing = True
            bank._beam_on_countdown = 0.0
            bank._dwell = 0.0

    def tick(self):
        from engine import host_loop
        from engine.appc import effect_queue
        from tests.helpers import oracle_k0
        self.n += 1
        self.clock[0] += DT
        with effect_queue.scope():
            self.light()
        for s in self.order:
            oracle_k0.step_every_weapon(s, DT)
        with effect_queue.scope():
            host_loop._advance_combat(list(self.order), DT,
                                      ship_instances=self.instances,
                                      push_render_data=False)
        self.end_tick()


def observe(w):
    """THE OBSERVATION (controller ruling C1): today's spies. Every
    presentation output in order, and per tick the rests presented (their
    bank and target), their number whichever side presented them, and the
    rests skipped as gone. E1 retargets exactly this function to its native
    readback / presentation observer (and re-installs nothing else); its
    rows must not change."""
    import _dauntless_host as _h
    from engine import host_io
    from engine.appc import hit_vfx, native_combat as nc
    from tests.helpers.k3_fight import capture_native_shield_hits
    mp = w.mp
    w.rests = []

    def counts():
        c = nc.counts()
        return (c.get("k2_present_python", 0) + c.get("k2_present_native", 0),
                c.get("k2_present_gone", 0))
    w.counts0 = counts()

    def end_tick():
        now = counts()
        w.trace.append(["rests", w.n, w.rests, now[0] - w.counts0[0],
                        now[1] - w.counts0[1]])
        w.counts0 = now
        w.rests = []
    w.end_tick = end_tick

    def obj(h):
        return w.label(nc.row_object(h))

    def shield_row(iid_present, point, rgba, intensity, radius):
        w.trace.append(["shield", w.n, iid_present, _hx(point),
                        [_hx(float(c)) for c in rgba], _hx(float(intensity)),
                        _hx(float(radius))])

    real_drain = _h.combat_k2_drain

    def drain():
        entries = real_drain()
        for e in entries:
            w.rests.append([obj(e[0]), obj(e[1])])
        return entries
    mp.setattr(_h, "combat_k2_drain", drain)

    def native(item):
        w.rests.append([obj(item[0]), obj(item[1])])
        shield_row(item[2] is not None, item[3], item[5], item[6], item[7])
    capture_native_shield_hits(mp, native)

    def vfx(position, normal=None, severity=None, *, instance_id=None,
            body_point=None, body_normal=None, weapon_kind=1, spark_count=0,
            pSet=None):
        w.trace.append(["hit_vfx", w.n, _hx(position), _hx(normal),
                        int(severity), w.iid(instance_id),
                        _hx(body_point), _hx(body_normal), weapon_kind,
                        spark_count, None if pSet is None else
                        pSet.GetName()])
    mp.setattr(hit_vfx, "spawn", vfx)
    real_shield = host_io.shield_hit

    def shield_hit(iid, point, rgba=(0.0, 0.0, 0.0, 0.0), intensity=1.0,
                   radius=0.0):
        shield_row(iid is not None, point, rgba, intensity, radius)
        return real_shield(iid, point, rgba, intensity, radius)
    mp.setattr(host_io, "shield_hit", shield_hit)
    real_w2b = host_io.world_to_body

    def world_to_body(iid, point, normal, drawn=False):
        out = real_w2b(iid, point, normal, drawn)
        w.trace.append(["world_to_body", w.n, w.iid(iid), _hx(point),
                        _hx(normal), _hx(out)])
        return out
    mp.setattr(host_io, "world_to_body", world_to_body)


def run(mp, case) -> list:
    import _dauntless_host as _h
    from engine.appc import native_combat as nc
    from tests.helpers import k1_fight
    from tests.helpers.headless_models import Models
    k1_fight._seed_every_rng(0)
    with Models(mp) as models:
        w = World(mp, case, models)
        try:
            if case.get("shields_off"):
                w.target.GetShields().TurnOff()
            observe(w)
            for _ in range(case.get("ticks", 30)):
                w.tick()
            w.trace.append(["end", [w.label(b) for b in w.lit]])
        finally:
            if _h.combat_k2_open():
                _h.combat_k2_abandon()
            w.close()
            nc.reset()
    return cv.canon(w.trace)


CASES = {
    # Shields up on an instanced target: the shield splash.
    "shielded": {"instances": ("Galaxy", "Vorcha"), "ticks": 20},
    # Shields down: the hull flash at the mesh impact, its body anchor
    # (review I6: a real normal) and no sparks (a rest's slice is below the
    # spark threshold).
    "unshielded": {"instances": ("Galaxy", "Vorcha"), "shields_off": True,
                   "ticks": 30},
    # The same with a bank damage high enough that a rest's slice passes
    # the spark threshold: sparks on the anchored flash.
    "sparks": {"instances": ("Galaxy", "Vorcha"), "shields_off": True,
               "max_damage": 100000.0, "ticks": 12},
    # Shields down on a target with no render instance: no anchor, no
    # sparks.
    "no_instance": {"instances": ("Galaxy",), "shields_off": True,
                    "ticks": 12},
    # A rock target (the rock spark kind).
    "rock": {"instances": ("Galaxy", "Rock"), "target": "Rock",
             "rock": True, "ticks": 20},
}
#: Not recorded: a rest naming an object freed between the walk and the
#: drain (``gone`` is recorded every tick, always 0 here). A free there
#: needs a reconfigure (rowless.forget_row), which closes the open K2
#: session, or the release of a live fleet object mid-step; Track E pins
#: the skip in its own test.


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_k2_rest_vectors.py",
                             "k2_rest_vectors.json.gz", sys.argv[1:]))
