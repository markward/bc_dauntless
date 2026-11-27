"""The damage-system queues' recorder (native App layer Stage 9+10, Task 0,
R7; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§6.1, §6.2 C3 and §9 R7).

REPLAY ONLY since Stage 9+10 CLEANUP-C: the Python this recorded is
deleted (Track C), so its ``--record`` entry point went with it (as Task
D6 did for R8-R11); the vector file is the contract, never re-recorded.

Track C3 moves ``warp_core_breach`` (the armed FIFO, the breached set, the
growing wounds), ``visible_damage`` (the pending queue, its age and its
wall-clock budget) and ``internal_blast`` (the queue, cap 64, and its age)
into native tables walked at their lines in ``cb.damage_sys``. This records
today's Python over directed op streams (:data:`CASES`).

THE WORLD (per case): ships ``S0``, ``S1``, ... (``sdk_ai_world``'s
equipment plus a warp core ``Core``, every subsystem at its own body-frame
mount, a 2 GU radius, each ship at its own place and heading) in one
registered set. The render instances are REAL: the renderer is brought up
headless and a stock Galaxy hull is placed per realised ship
(``tests/helpers/headless_models.py``, review C2), held in a
``fake_instances`` map that ops change (``realise`` / ``unrealise``), so
``ray_trace_mesh`` and ``world_to_body`` really hit or miss. Instances are
recorded by label (``I0``, ``I1``, ... in placement order), never by id.
The spies (:func:`install`) call the REAL ``host_io`` bodies and record
their arguments and results; ``shockwaves.spawn``, ``hit_vfx.spawn`` and
``hull_breakup.after_wear`` record theirs. ``visible_damage``'s budget
clock is injected: read `n` of a tick returns ``n * step`` seconds
(``("clock", step_s)``; a step of 0.75 ms puts a read exactly on the 3 ms
budget).

THE TRACE: ``["op", op]`` (floats by hex), one row per spied call
``[tick, name, args...]`` (floats by hex, ships and instances by label),
``["react", ...]`` when armed actions run, ``["raised", ...]``, and
``["tables", tick, ...]`` after a tick that changed them (:func:`tables`).

WHAT A PORT CHANGES: the table reads (:func:`tables`), the walks
(:func:`tick`) and the spies (:func:`install`). C3's native tables call the
host's own binding bodies, so :func:`install` must then observe those calls
through C3's native observer and re-install the native callouts
(``after_wear``, ``log_swallowed``) with its spies for the run, restoring
them after; the rows it produces must not change.

AS PORTED (Task C3): :func:`tables` reads the native readbacks
(``warp_core_breach.armed`` / ``breached`` / ``growing``,
``visible_damage.entries``, ``internal_blast.entries``: the same fields);
:func:`install` observes the mesh queries, records and shockwave through
``_dauntless_host.dq_set_observer`` (called after each REAL binding body,
with the arguments the deleted Python passed host_io / shockwaves.spawn),
producing the old spies' rows; an exit flash through the blast's
``dq_set_hit_vfx_observer`` seam (OVR-1 fix round 2 F4d); ``after_wear`` at
the part check's TEST-ONLY observer (tests/helpers/part_check.py,
checkpoint A sweep A2), in place of the C part check, and at its module
patch for a Python caller; swallows are seen at the C log's observer (OVR-1
slice 4f: native code calls the log directly). :func:`tick` is unchanged.
"""
from __future__ import annotations
from tests.helpers import sub_members as _sm

from tests.helpers import obj_members  # noqa: E402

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
    armed = [w.label(s) for s in wcb.armed()]
    breached = sorted(w.label(s) for s in wcb.breached())
    growing = [[w.label(e["ship"]), _f(e["age"]), e["next"]]
               for e in wcb.growing()]
    pending = []
    for e in vd.entries():
        row = [w.label(e["ship"]), e["kind"], _v(e["pt"]), _f(e["age"])]
        for k in ("influ", "strength", "radius", "intensity", "dent"):
            if k in e:
                row.append([k, _f(e[k])])
        if "tangent" in e:
            row.append(["tangent", _v(e["tangent"])])
        pending.append(row)
    blasts = [[w.label(e["ship"]), e["sub"].GetName(), _f(e["radius"]),
               _f(e["age"])] for e in ib.entries()]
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
    def __init__(self, mp, models):
        from tests.helpers import fake_instances
        self.mp = mp
        self.models = models
        self.trace = []
        self.labels = cv.Labels()
        self.by_label = {}
        self.iid_labels = {}
        self.instances = fake_instances.make()
        self.armed = {}
        self.tick_no = 0
        self.reads = 0
        self.step_s = 0.0005
        self.last_tables = None

    def label(self, obj):
        return self.labels.get(obj)

    def obj(self, label):
        return self.by_label[label]

    def iid(self, iid):
        """An instance id by its label (placement order); None as is."""
        if iid is None:
            return None
        return self.iid_labels.get((iid.index, iid.generation), "<iid>")

    def clock(self):
        """visible_damage's budget clock: read n of this tick is n * step
        seconds (exact multiples: 4 reads of 0.75 ms are 3.0 ms)."""
        self.reads += 1
        return self.reads * self.step_s

    def row(self, name, *args):
        self.trace.append([self.tick_no, name] + [cv.norm(a, self.labels)
                                                  for a in args])

    def fire(self, kind, label):
        actions = self.armed.pop((kind, label), None)
        if actions is not None:
            self.trace.append([self.tick_no, "react", kind, label,
                               cv.hexify(actions)])
            for a in actions:
                do(self, a)

    def realise(self, label):
        ship = self.obj(label)
        iid = self.models.place(ship, "galaxy")
        self.iid_labels[(iid.index, iid.generation)] = "I%d" % len(
            self.iid_labels)
        self.instances[ship] = iid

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
                _sm.put(sub, _position=TGPoint3(*m))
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


def install(w):
    """The spies. The damage queues lay their records natively through the
    host's REAL binding bodies; ``_dauntless_host.dq_set_observer`` reports
    each call after it (with the arguments the deleted Python passed host_io
    and shockwaves.spawn), and the rows are the old host_io spies' (run()
    clears the observer). An exit flash is seen through the blast's
    TEST-ONLY seam (``dq_set_hit_vfx_observer``; the blast calls the C spawn
    directly, OVR-1 fix round 2 F4d), a Python ``hit_vfx.spawn`` call at its
    module patch; ``hull_breakup.after_wear`` at the part check's TEST-ONLY
    observer in place of the C part check, and at its module patch
    (tests/helpers/part_check.py); every swallow is seen at the C log's
    observer (tests/helpers/swallow_observer.py)."""
    import _dauntless_host as _h
    from engine.appc import hit_vfx
    from engine.appc.math import TGPoint3
    from tests.helpers import part_check
    mp = w.mp

    def observe(name, *args):
        if name == "hull_damage_add":
            iid, point, normal, radius, wear, kind, rest_frame = args
            w.row("hull_damage_add", w.iid(iid), point, normal, radius, wear,
                  kind, rest_frame)
            w.fire("hull_damage_add", w.iid(iid))
        elif name == "damage_decal_add":
            iid, point, normal, radius, intensity, wclass, t, kw = args
            w.row("damage_decal_add", w.iid(iid), point, normal, radius,
                  intensity, wclass, t, sorted(kw.items()))
        elif name == "breach_burst":
            iid, body_point, radius = args
            w.row("breach_burst", w.iid(iid), body_point, radius)
        elif name == "ray_trace_mesh":
            iid, origin, direction, max_dist, rest_pose, hit = args
            w.row("ray_trace_mesh", w.iid(iid), origin, direction, max_dist,
                  rest_pose, hit)
        elif name == "world_to_body":
            iid, point, normal, out = args
            w.row("world_to_body", w.iid(iid), point, normal, out)
        elif name == "shockwave":
            centre, radius, lifetime, pSet = args
            w.row("shockwave", TGPoint3(*centre), radius, lifetime,
                  None if pSet is None else pSet.GetName())
        else:
            raise AssertionError("unobserved damage-queue call %r" % (name,))
    _h.dq_set_observer(observe)

    def vfx(point, normal=None, severity=None, **kw):
        kw = dict(kw)
        if "instance_id" in kw:
            kw["instance_id"] = w.iid(kw["instance_id"])
        w.row("hit_vfx", point, normal, getattr(severity, "name", severity),
              sorted((k, cv.norm(v, w.labels)) for k, v in kw.items()
                     if k != "pSet"))
    # An internal blast's exit flash: the C spawn, called directly (OVR-1
    # fix round 2 F4d), seen through the blast's TEST-ONLY seam IN PLACE of
    # it (as the module patch stood in for it); a Python caller of
    # hit_vfx.spawn still meets the module patch.
    _h.dq_set_hit_vfx_observer(lambda point, kw, body: vfx(point, **kw))
    mp.setattr(hit_vfx, "spawn", vfx)

    def after_wear(ship, iid, ship_instances=None):
        label = w.label(ship)
        w.row("after_wear", label, w.iid(iid), ship_instances is not None)
        w.fire("after_wear", label)
    # The part check: the C callers' observer IN PLACE of the C after_wear
    # (as the module patch stood in for it while they looked it up), and
    # the module patch for a Python caller (checkpoint A sweep A2).
    part_check.after_wear(mp, after_wear)

    # Every swallow, Python's and native code's (the C log's TEST-ONLY
    # observer, dev_log.h: native code calls it directly, OVR-1 slice 4f):
    # the row, then the log.
    from tests.helpers import swallow_observer
    swallow_observer.observe(
        mp, lambda context, exc: w.row(
            "swallowed", context,
            None if exc is None else type(exc).__name__))
    mp.setattr("builtins.print", lambda *a, **k: None)


def do(w, op):
    from engine.appc import warp_core_breach as wcb, visible_damage as vd
    from engine.appc import internal_blast as ib
    from engine.appc.math import TGPoint3
    kind = op[0]
    if kind == "ship":
        w.ship(op[1])
    elif kind == "realise":
        w.realise(op[1])
    elif kind == "unrealise":
        w.instances.pop(w.obj(op[1]), None)
    elif kind == "arm":
        wcb.arm(w.obj(op[1]))
    elif kind == "vd_world":
        _, label, pt, r, dmg = op[:5]
        if len(op) > 5:
            # The blast's hole scale (C state since C runtime phase 2 Task
            # 12 slice 3: death_native.h; visible_damage.hole_scale is gone).
            import _dauntless_host as _hd
            prev = _hd.death_hole_scale(op[5])
            try:
                vd.queue_world_hole(w.obj(label), TGPoint3(*pt), r, dmg)
            finally:
                _hd.death_hole_scale(prev)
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
        # SetVisibleDamageRadiusModifier's member, raw (the old attribute
        # write; C runtime phase 2 Task 8: the native record's).
        obj_members.put(w.obj(op[1]), vis_dmg_radius_mod=op[2])
    elif kind == "clear_for":
        vd.clear_for(w.obj(op[1]))
    elif kind == "ib":
        ib.queue(_sub(w.obj(op[1]), op[2]))
    elif kind == "ib_many":
        # Each blast distinguishable (its radius), so the table shows which
        # end the cap evicts.
        for k in range(op[2]):
            sub = _sub(w.obj(op[1]), ("Sensors", "T")[k % 2])
            sub.SetRadius(0.3 + 0.01 * k)
            ib.queue(sub)
    elif kind == "dying":
        w.obj(op[1]).SetDying(True)
    elif kind == "clock":
        w.step_s = op[1]
    elif kind == "on":
        w.armed[(op[1], op[2])] = op[3]
    elif kind == "raise":
        raise RuntimeError("armed raise")
    elif kind == "tick":
        w.tick_no += 1
        w.reads = 0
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
    from tests.helpers.headless_models import Models
    reset()
    pset = App.SetClass_Create()
    pset.SetName("Q")
    App.g_kSetManager._sets.clear()
    App.g_kSetManager._sets["Q"] = pset
    k1_fight._seed_every_rng(0)
    try:
        with Models(mp) as models:
            w = World(mp, models)
            install(w)
            for op in ops:
                w.trace.append(["op", cv.hexify(list(op))])
                try:
                    do(w, op)
                except Exception as e:
                    w.trace.append(["raised", type(e).__name__, str(e)])
            w.trace.append(["end", tables(w)])
    finally:
        import _dauntless_host as _h
        _h.dq_set_observer(None)
        _h.dq_set_hit_vfx_observer(None)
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
        ("realise", "S0"), ("realise", "S1"), ("realise", "S2"),
        ("arm", "S2"), ("arm", "S0"), ("arm", "S3"), ("arm", "S2"),
        ("on", "after_wear", "S0", [("arm", "S1"), ("arm", "S0")])]
        + _ticks(6) + [("arm", "S0")] + _ticks(2),
    # A chain armed inside a detonation's own tick: S1's wound's first
    # record arms S2 (hull_damage_add on S1's instance I1 -> arm S2),
    # drained in the same while loop.
    "breach_chain_same_tick": _ships(3) + [
        ("realise", "S0"), ("realise", "S1"), ("realise", "S2"),
        ("on", "hull_damage_add", "I1", [("arm", "S2")]),
        ("arm", "S1"), ("arm", "S0")] + _ticks(6, 0.5),
    # visible damage: world holes (with a hole scale), body volumes,
    # scuffs, an unrealised ship's entries ageing to 5 s, realisation mid
    # queue, clear_for, a radius modifier, the blow-through strength.
    "visible_damage": _ships(3) + [
        ("realise", "S0"),
        ("vd_world", "S0", (0.5, 1.0, 0.2), 0.5, 300.0),
        ("vd_world", "S0", (31.0, 4.0, 1.0), 0.8, 600.0, 1.6),
        ("vd_body", "S1", (0.2, -0.4, 0.1), 0.3, 300.0),
        ("vd_scuff", "S0", (1.0, 0.0, 0.0), 0.4, (0.0, 1.0, 0.0), 0.8, 0.5),
        ("vd_body", "S2", (0.0, 0.0, 0.0), 0.1, 50.0),
        ("vd_radius_mod", "S0", 1.5),
        ("vd_body", "S0", (0.0, 0.9, -0.3), 0.2, 900.0)] + _ticks(2) + [
        ("realise", "S2"), ("clear_for", "S1")] + _ticks(2) + [
        ("vd_body", "S1", (0.1, 0.1, 0.1), 0.2, 300.0)] + _ticks(22),
    # The budget: a slow clock (2 ms a read) keeps entries for later ticks
    # (at least one emits each tick); a budget-held entry never ages. Then
    # 0.75 ms a read: the 5th entry's check reads EXACTLY 3.0 ms (held:
    # `>=`), and an unrealised entry ages.
    "visible_damage_budget": _ships(2) + [
        ("realise", "S0"), ("clock", 0.002)]
        + [("vd_world", "S0", (0.1 * k, 0.5, 0.0), 0.3, 300.0)
           for k in range(6)]
        + [("vd_body", "S1", (0.0, 0.2, 0.0), 0.3, 300.0)] + _ticks(3)
        + [("clock", 0.00075)]
        + [("vd_world", "S0", (0.0, 0.2 + 0.1 * k, 0.1), 0.3, 300.0)
           for k in range(7)] + _ticks(2)
        + [("clock", 0.0), ("realise", "S1")] + _ticks(2),
    # internal blasts: the hull and a dying ship are refused, an
    # unrealised ship's blast ages to 5 s, exits found by the real mesh
    # trace (contained when none), 70 distinguishable blasts queued on an
    # unrealised ship: the cap keeps 64, the OLDEST six dropped;
    # after_wear raising (swallowed).
    "internal_blast": _ships(3) + [
        ("realise", "S0"), ("realise", "S2"),
        ("ib", "S0", "Sensors"), ("ib", "S0", "H"), ("ib", "S0", "T"),
        ("ib", "S1", "WES"), ("dying", "S2"), ("ib", "S2", "Sensors"),
        ("on", "after_wear", "S0", [("raise",)])] + _ticks(2)
        + [("ib_many", "S1", 70)] + _ticks(22),
}
