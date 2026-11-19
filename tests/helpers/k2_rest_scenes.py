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
queue's scope). Render instances are made headless
(``create_instance``) and held in a ``fake_instances`` map.

PER TICK: ``["drained", tick, entries]`` (what ``combat_k2_drain`` handed
back to Python: handles as labels, floats by hex),
``["native_shield", tick, item]`` (a shield splash the drain presented
natively), every ``hit_vfx`` spawn, ``shield_hit`` and ``world_to_body``
with their arguments (the instance only as present or not), and
``["counts", tick, k2_present_python, k2_present_gone,
k2_present_native]``. The spies are all in :func:`install`: E retargets them
(the native presentation observer) and nothing else; the counts stay.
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
    def __init__(self, mp, case):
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
        self.iids = []
        mapping = {}
        for name in case.get("instances", ()):
            i = _h.create_instance(0)
            p = self.ships[name].GetWorldLocation()
            _h.set_world_transform(i, [1.0, 0.0, 0.0, p.x,
                                       0.0, 1.0, 0.0, p.y,
                                       0.0, 0.0, 1.0, p.z,
                                       0.0, 0.0, 0.0, 1.0])
            self.iids.append(i)
            mapping[self.ships[name]] = i
        self.instances = fake_instances.make(mapping)
        target = self.ships[case.get("target", "Vorcha")]
        self.target = target
        self.lit = _banks_in_arc(self.ships["Galaxy"], target)

    def label(self, obj):
        if obj is None:
            return None
        return self.labels.get(id(obj), "<%s>" % type(obj).__name__)

    def close(self):
        import App
        import _dauntless_host as _h
        App.g_kSetManager.DeleteSet(self.tag)
        for i in self.iids:
            _h.destroy_instance(i)
        App.g_kModelPropertyManager.ClearLocalTemplates()

    def light(self):
        for bank in self.lit:
            bank._target = self.target
            bank._firing = True
            bank._beam_on_countdown = 0.0
            bank._dwell = 0.0

    def tick(self):
        from engine import host_loop
        from engine.appc import effect_queue, native_combat as nc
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
        c = nc.counts()
        self.trace.append(["counts", self.n, c.get("k2_present_python", 0),
                           c.get("k2_present_gone", 0),
                           c.get("k2_present_native", 0)])


def install(w, case):
    import _dauntless_host as _h
    from engine import host_io
    from engine.appc import hit_vfx, native_combat as nc
    from tests.helpers.k3_fight import capture_native_shield_hits
    mp = w.mp

    def obj(h):
        return w.label(nc.row_object(h)) if isinstance(h, int) else _hx(h)

    real_drain = _h.combat_k2_drain

    def drain():
        entries = real_drain()
        rows = []
        for e in entries:
            rows.append([obj(h) for h in e[:4]] + [_hx(x) for x in e[4:]])
        w.trace.append(["drained", w.n, rows])
        return entries
    mp.setattr(_h, "combat_k2_drain", drain)
    capture_native_shield_hits(mp, lambda item: w.trace.append(
        ["native_shield", w.n, obj(item[0]), obj(item[1]),
         item[2] is not None, _hx(item[3]), _hx(item[4]), list(item[5]),
         _hx(float(item[6])), _hx(float(item[7]))]))

    def vfx(position, normal=None, severity=None, *, instance_id=None,
            body_point=None, body_normal=None, weapon_kind=1, spark_count=0,
            pSet=None):
        w.trace.append(["hit_vfx", w.n, _hx(position), _hx(normal),
                        int(severity), instance_id is not None,
                        _hx(body_point), _hx(body_normal), weapon_kind,
                        spark_count, None if pSet is None else
                        pSet.GetName()])
    mp.setattr(hit_vfx, "spawn", vfx)
    real_shield = host_io.shield_hit

    def shield_hit(iid, point, rgba=(0.0, 0.0, 0.0, 0.0), intensity=1.0,
                   radius=0.0):
        w.trace.append(["shield_hit", w.n, iid is not None, _hx(point),
                        list(rgba), _hx(float(intensity)),
                        _hx(float(radius))])
        return real_shield(iid, point, rgba, intensity, radius)
    mp.setattr(host_io, "shield_hit", shield_hit)
    real_w2b = host_io.world_to_body

    def world_to_body(iid, point, normal, drawn=False):
        out = real_w2b(iid, point, normal, drawn)
        w.trace.append(["world_to_body", w.n, iid is not None, _hx(point),
                        _hx(normal), _hx(out)])
        return out
    mp.setattr(host_io, "world_to_body", world_to_body)


def run(mp, case) -> list:
    import _dauntless_host as _h
    from engine.appc import native_combat as nc
    from tests.helpers import k1_fight
    k1_fight._seed_every_rng(0)
    w = World(mp, case)
    try:
        if case.get("shields_off"):
            w.target.GetShields().TurnOff()
        install(w, case)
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
    # Shields up on an instanced target: the drain presents the splash
    # natively (nothing handed back).
    "shielded": {"instances": ("Galaxy", "Vorcha"), "ticks": 20},
    # Shields down: every rest is handed back and presented in Python
    # (the hull flash, sparks over the threshold, the body anchor).
    "unshielded": {"instances": ("Galaxy", "Vorcha"), "shields_off": True,
                   "ticks": 30},
    # Shields down on a target with no render instance: no anchor, no
    # sparks.
    "no_instance": {"instances": ("Galaxy",), "shields_off": True,
                    "ticks": 12},
    # A rock target (the rock spark kind).
    "rock": {"instances": ("Galaxy", "Rock"), "target": "Rock",
             "rock": True, "ticks": 20},
}
#: Headless there is no mesh to trace, so every rest's impact is the
#: target-centre fallback with no normal: no body anchor, no sparks. That
#: half of the hull visual (world_to_body, the spark count) is held by R9
#: (hit_present_vectors), whose ``_hull_impact_visual`` body Track E shares.
#: Not recorded: a rest naming an object freed between the walk and the
#: drain (k2_present_gone). A free there needs a reconfigure
#: (rowless.forget_row), which closes the open K2 session, or the release
#: of a live fleet object mid-step; Track E pins the skip in its own test.


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_k2_rest_vectors.py",
                             "k2_rest_vectors.json.gz", sys.argv[1:]))
