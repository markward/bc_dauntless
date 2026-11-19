"""The damage-system queues' recorder (native App layer Stage 9+10, Task 0,
R7; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§6.1, §6.2 C3 and §9 R7).

Track C3 moves ``warp_core_breach`` (the armed FIFO, the breached set, the
growing wounds), ``visible_damage`` (the pending queue, its age and its
wall-clock budget) and ``internal_blast`` (the queue, cap 64, and its age)
into native tables walked at their lines in ``cb.damage_sys``. This records
today's Python over directed op streams (:data:`CASES`).

THE WORLD (per case): ships ``S0``, ``S1``, ... (``sdk_ai_world``'s
equipment plus a warp core ``Core``, every subsystem at its own body-frame
mount, a 2 GU radius, each ship at its own place and heading) in one
registered set; the render instances are a ``fake_instances`` map that ops
change (``realise`` / ``unrealise``). The renderer is a spy
(:func:`install`): ``host_io.hull_damage_add`` / ``damage_decal_add`` /
``breach_burst`` record their arguments, ``host_io.ray_trace_mesh`` and
``host_io.world_to_body`` answer from a fixed rule of their inputs (a hit
for some rays, a miss for others) and record the call;
``shockwaves.spawn``, ``hit_vfx.spawn`` and ``hull_breakup.after_wear``
record theirs. ``visible_damage``'s budget clock is injected: each read
advances it by the case's step (``("clock", ms)``).

THE TRACE: ``["op", op]``, one row per spied call
``[tick, name, args...]`` (floats by hex, ships by label), ``["react",
...]`` when armed actions run, ``["raised", ...]``, and ``["tables", tick,
...]`` after a tick that changed them (:func:`tables`). The table reads are
only in :func:`tables` and the walks only in :func:`tick`: the port changes
those two and nothing else.
"""
from __future__ import annotations

from tests.helpers import contract_vectors as cv

FORMAT = 1


def _f(x):
    return cv.hexf(x)


def _v(t):
    return None if t is None else [_f(c) for c in t]


# ── the tables and the walks (the only two places a port changes) ──────────

def tables(w) -> list:
    from engine.appc import warp_core_breach as wcb, visible_damage as vd
    from engine.appc import internal_blast as ib
    armed = [w.label(s) for s in wcb._armed]
    breached = sorted(w.label(s) for s in wcb._breached)
    growing = [[w.label(e["ship"]), _f(e["age"]), e["next"]]
               for e in wcb._growing]
    pending = []
    for e in vd._pending:
        row = [w.label(e["ship"]), e["kind"], _v(e["pt"]), _f(e["age"])]
        for k in ("influ", "strength", "radius", "intensity", "dent"):
            if k in e:
                row.append([k, _f(e[k])])
        if "tangent" in e:
            row.append(["tangent", _v(e["tangent"])])
        pending.append(row)
    blasts = [[w.label(e["ship"]), e["sub"].GetName(), _f(e["radius"]),
               _f(e["age"])] for e in ib._pending]
    return [armed, breached, growing, pending, blasts]


def tick(w, dt) -> None:
    """cb.damage_sys's three queues in the host's order
    (host_loop._advance_combat_step: warp_core_breach, visible_damage,
    internal_blast), the instances map and the injected clock passed."""
    from engine.appc import warp_core_breach as wcb, visible_damage as vd
    from engine.appc import internal_blast as ib
    wcb.advance(dt, ship_instances=w.instances)
    vd.advance(dt, ship_instances=w.instances, clock=w.clock)
    ib.advance(dt, ship_instances=w.instances)


def reset() -> None:
    from engine.appc import warp_core_breach as wcb, visible_damage as vd
    from engine.appc import internal_blast as ib
    wcb.reset()
    vd.reset()
    ib.reset()


# ── the world ────────────────────────────────────────────────────────────────

class World:
    def __init__(self, mp):
        from tests.helpers import fake_instances
        self.mp = mp
        self.trace = []
        self.labels = cv.Labels()
        self.by_label = {}
        self.instances = fake_instances.make()
        self.armed = {}
        self.tick_no = 0
        self.now = 0.0
        self.clock_step = 0.5
        self.last_tables = None

    def label(self, obj):
        return self.labels.get(obj)

    def obj(self, label):
        return self.by_label[label]

    def clock(self):
        """visible_damage's budget clock: seconds, `clock_step` ms a read."""
        self.now += self.clock_step / 1000.0
        return self.now

    def row(self, name, *args):
        self.trace.append([self.tick_no, name] + [cv.norm(a, self.labels)
                                                  for a in args])

    def fire(self, kind, label):
        actions = self.armed.pop((kind, label), None)
        if actions is not None:
            self.trace.append([self.tick_no, "react", kind, label,
                               cv.canon(actions)])
            for a in actions:
                do(self, a)

    def ship(self, label):
        import App
        from engine.appc.math import TGPoint3
        from engine.appc.subsystems import PowerSubsystem
        from tests.helpers.sdk_ai_world import _equipped_ship
        n = len(self.by_label)
        ship = _equipped_ship(30.0 * n, 5.0 * n)
        ship.SetRadius(2.0 + 0.5 * n)
        core = PowerSubsystem("Core")
        core.SetMaxCondition(100.0)
        core.SetCondition(100.0)
        core.SetRadius(0.6)
        ship.SetPowerSubsystem(core)
        mounts = {"Core": (0.0, -0.5, 0.1), "Sensors": (0.0, 1.2, 0.3),
                  "IES": (0.0, -1.4, 0.0), "WES": (0.8, -1.0, 0.0),
                  "T": (0.0, 1.5, -0.2), "Sh": (0.0, 0.0, 0.4)}
        for sub in _subs(ship):
            m = mounts.get(sub.GetName())
            if m is not None:
                sub._position = TGPoint3(*m)
            if sub.GetName() in ("Sensors", "T", "WES"):
                sub.SetRadius(0.5 + 0.1 * n)
        if n % 2:
            from engine.appc.math import TGMatrix3
            rot = TGMatrix3()
            rot.MakeZRotation(0.5 * n)
            ship.SetMatrixRotation(rot)
        assert self.labels.name(ship, "S") == label
        self.by_label[label] = ship
        App.g_kSetManager._sets["Q"].AddObjectToSet(ship, label)
        return ship


def _subs(ship):
    from engine.appc.combat import _iter_subsystems
    out = [ship.GetHull(), ship.GetPowerSubsystem()]
    for s in _iter_subsystems(ship):
        if s is not None and all(s is not o for o in out):
            out.append(s)
    return out


def _sub(ship, name):
    for s in _subs(ship):
        if s.GetName() == name:
            return s
    raise KeyError(name)


def _hits(origin, direction, max_dist):
    """The scripted renderer: a ray hits at 0.3 or 0.6 of its length, normal
    back along it, unless the rule says miss (a fixed function of the
    inputs)."""
    k = int(round((direction[0] * 7.0 + direction[1] * 3.0
                   + direction[2] * 5.0) * 10.0)) % 3
    if k == 0:
        return None
    d = max_dist * (0.3 if k == 1 else 0.6)
    p = (origin[0] + direction[0] * d, origin[1] + direction[1] * d,
         origin[2] + direction[2] * d)
    return (p, (-direction[0], -direction[1], -direction[2]), d)


def install(w):
    from engine import host_io
    from engine.appc import shockwaves, hit_vfx, hull_breakup
    mp = w.mp

    def hull_damage_add(iid, point, normal, radius, wear, kind,
                        rest_frame=False, *rest, **kw):
        w.row("hull_damage_add", iid, point, normal, radius, wear, kind,
              rest_frame)
        w.fire("hull_damage_add", iid)

    def damage_decal_add(iid, point, normal, radius, intensity, wclass,
                         t, **kw):
        w.row("damage_decal_add", iid, point, normal, radius, intensity,
              wclass, t, sorted(kw.items()))

    def breach_burst(iid, body_point, radius):
        w.row("breach_burst", iid, body_point, radius)

    def ray_trace_mesh(iid, origin, direction, max_dist, rest_pose=False,
                       drawn=False):
        hit = _hits(origin, direction, max_dist)
        w.row("ray_trace_mesh", iid, origin, direction, max_dist, rest_pose,
              hit is not None)
        return hit

    def world_to_body(iid, point, normal, drawn=False):
        out = None if iid % 2 else (
            (point[0] * 0.5, point[1] * 0.5, point[2] * 0.5),
            tuple(normal))
        w.row("world_to_body", iid, point, normal, out is not None)
        return out
    mp.setattr(host_io, "hull_damage_add", hull_damage_add)
    mp.setattr(host_io, "damage_decal_add", damage_decal_add)
    mp.setattr(host_io, "breach_burst", breach_burst)
    mp.setattr(host_io, "ray_trace_mesh", ray_trace_mesh)
    mp.setattr(host_io, "world_to_body", world_to_body)

    def shock(centre, radius, lifetime, pSet=None, **kw):
        w.row("shockwave", centre, radius, lifetime,
              None if pSet is None else pSet.GetName())
    mp.setattr(shockwaves, "spawn", shock)

    def vfx(point, normal=None, severity=None, **kw):
        w.row("hit_vfx", point, normal, getattr(severity, "name", severity),
              sorted((k, cv.norm(v, w.labels)) for k, v in kw.items()
                     if k != "pSet"))
    mp.setattr(hit_vfx, "spawn", vfx)

    def after_wear(ship, iid, ship_instances=None):
        label = w.label(ship)
        w.row("after_wear", label, iid, ship_instances is not None)
        w.fire("after_wear", label)
    mp.setattr(hull_breakup, "after_wear", after_wear)

    from engine import dev_mode
    swallowed = dev_mode.log_swallowed

    def log_w(context, exc=None, *a, **k):
        w.row("swallowed", context, None if exc is None else type(
            exc).__name__)
        return swallowed(context, exc, *a, **k)
    mp.setattr(dev_mode, "log_swallowed", log_w)
    mp.setattr("builtins.print", lambda *a, **k: None)


def do(w, op):
    from engine.appc import warp_core_breach as wcb, visible_damage as vd
    from engine.appc import internal_blast as ib
    from engine.appc.math import TGPoint3
    kind = op[0]
    if kind == "ship":
        w.ship(op[1])
    elif kind == "realise":
        w.instances[w.obj(op[1])] = op[2]
    elif kind == "unrealise":
        w.instances.pop(w.obj(op[1]), None)
    elif kind == "arm":
        wcb.arm(w.obj(op[1]))
    elif kind == "vd_world":
        _, label, pt, r, dmg = op[:5]
        if len(op) > 5:
            with vd.hole_scale(op[5]):
                vd.queue_world_hole(w.obj(label), TGPoint3(*pt), r, dmg)
        else:
            vd.queue_world_hole(w.obj(label), TGPoint3(*pt), r, dmg)
    elif kind == "vd_body":
        _, label, pt, influ, strength = op
        vd.queue_body_volume(w.obj(label), *pt, influ, strength)
    elif kind == "vd_scuff":
        _, label, pt, radius, tangent, intensity, dent = op
        vd.queue_body_scuff(w.obj(label), *pt, radius, tuple(tangent),
                            intensity, dent)
    elif kind == "vd_radius_mod":
        w.obj(op[1])._vis_dmg_radius_mod = op[2]
    elif kind == "clear_for":
        vd.clear_for(w.obj(op[1]))
    elif kind == "ib":
        ib.queue(_sub(w.obj(op[1]), op[2]))
    elif kind == "ib_many":
        for k in range(op[2]):
            ib.queue(_sub(w.obj(op[1]), ("Sensors", "T", "WES")[k % 3]))
    elif kind == "dying":
        w.obj(op[1]).SetDying(True)
    elif kind == "clock":
        w.clock_step = op[1]
    elif kind == "on":
        w.armed[(op[1], op[2])] = op[3]
    elif kind == "raise":
        raise RuntimeError("armed raise")
    elif kind == "tick":
        w.tick_no += 1
        tick(w, op[1])
        now = tables(w)
        if now != w.last_tables:
            w.trace.append(["tables", w.tick_no, now])
            w.last_tables = now
    else:
        raise ValueError("unknown op %r" % (op,))


def run(mp, ops) -> list:
    import App
    from tests.helpers import k1_fight
    reset()
    pset = App.SetClass_Create()
    pset.SetName("Q")
    App.g_kSetManager._sets.clear()
    App.g_kSetManager._sets["Q"] = pset
    k1_fight._seed_every_rng(0)
    w = World(mp)
    install(w)
    try:
        for op in ops:
            w.trace.append(["op", cv.canon(list(op))])
            try:
                do(w, op)
            except Exception as e:
                w.trace.append(["raised", type(e).__name__, str(e)])
        w.trace.append(["end", tables(w)])
    finally:
        reset()
        App.g_kSetManager._sets.clear()
    return cv.canon(w.trace)


def _ships(n):
    return [("ship", "S%d" % i) for i in range(n)]


def _ticks(n, dt=0.25):
    return [("tick", dt)] * n


CASES = {
    # The breach FIFO: three armed in one tick (order kept), a duplicate
    # arm ignored, a breached ship's re-arm ignored, arms from after_wear
    # (drained by the same tick's while loop), an unrealised ship
    # detonating (shockwave, no wound), the wound's three records over 1 s
    # then after_wear.
    "breach_fifo": _ships(4) + [
        ("realise", "S0", 10), ("realise", "S1", 11), ("realise", "S2", 12),
        ("arm", "S2"), ("arm", "S0"), ("arm", "S3"), ("arm", "S2"),
        ("on", "after_wear", "S0", [("arm", "S1"), ("arm", "S0")])]
        + _ticks(6) + [("arm", "S0")] + _ticks(2),
    # A chain armed inside a detonation's own tick: S1's wound's first
    # record arms S2 (hull_damage_add on 11 -> arm S2), drained in the same
    # while loop.
    "breach_chain_same_tick": _ships(3) + [
        ("realise", "S0", 10), ("realise", "S1", 11), ("realise", "S2", 12),
        ("on", "hull_damage_add", 11, [("arm", "S2")]),
        ("arm", "S1"), ("arm", "S0")] + _ticks(6, 0.5),
    # visible damage: world holes (with a hole scale), body volumes,
    # scuffs, an unrealised ship's entries ageing to 5 s, realisation mid
    # queue, clear_for, a radius modifier, the blow-through strength.
    "visible_damage": _ships(3) + [
        ("realise", "S0", 10),
        ("vd_world", "S0", (0.5, 1.0, 0.2), 0.5, 300.0),
        ("vd_world", "S0", (31.0, 4.0, 1.0), 0.8, 600.0, 1.6),
        ("vd_body", "S1", (0.2, -0.4, 0.1), 0.3, 300.0),
        ("vd_scuff", "S0", (1.0, 0.0, 0.0), 0.4, (0.0, 1.0, 0.0), 0.8, 0.5),
        ("vd_body", "S2", (0.0, 0.0, 0.0), 0.1, 50.0),
        ("vd_radius_mod", "S0", 1.5),
        ("vd_body", "S0", (0.0, 0.9, -0.3), 0.2, 900.0)] + _ticks(2) + [
        ("realise", "S2", 12), ("clear_for", "S1")] + _ticks(2) + [
        ("vd_body", "S1", (0.1, 0.1, 0.1), 0.2, 300.0)] + _ticks(22),
    # The budget: a slow clock (2 ms a read) keeps entries for later ticks
    # (at least one emits each tick); a budget-held entry never ages.
    "visible_damage_budget": _ships(2) + [
        ("realise", "S0", 10), ("clock", 2.0)]
        + [("vd_world", "S0", (0.1 * k, 0.5, 0.0), 0.3, 300.0)
           for k in range(6)]
        + [("vd_body", "S1", (0.0, 0.2, 0.0), 0.3, 300.0)] + _ticks(3)
        + [("clock", 0.0), ("realise", "S1", 11)] + _ticks(2),
    # internal blasts: the hull and a dying ship are refused, an
    # unrealised ship's blast ages to 5 s, exits found by the scripted
    # trace (contained when none), the cap of 64 (oldest dropped),
    # after_wear raising (swallowed).
    "internal_blast": _ships(3) + [
        ("realise", "S0", 10), ("realise", "S2", 13),
        ("ib", "S0", "Sensors"), ("ib", "S0", "H"), ("ib", "S0", "T"),
        ("ib", "S1", "WES"), ("dying", "S2"), ("ib", "S2", "Sensors"),
        ("on", "after_wear", "S0", [("raise",)])] + _ticks(2)
        + [("ib_many", "S1", 70)] + _ticks(22),
}


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_damage_queue_vectors.py",
                             "damage_queue_vectors.json.gz", sys.argv[1:]))
