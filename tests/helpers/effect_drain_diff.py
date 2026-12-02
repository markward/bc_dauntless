"""The effect drain's recorder (native App layer Stage 9+10, Task 0, R8;
spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md §7.2
D4 and §9 R8).

REPLAY ONLY since Stage 9+10 Task D6: the Python this recorded is
deleted, so its ``--record`` entry point went with it (as Stage 8's
end did); the vector file is the contract, never re-recorded.

Track D4 moves ``effect_queue``'s drain and all its state (depth,
sessions, draining, boundary, held, errors, epoch, counts) into C. This
records today's Python drain over directed op streams (:data:`CASES`): the
delivery order, nesting (a flush inside a delivery delivers only what was
appended since, before the outer batch continues), the damage kinds held
on a non-boundary flush and re-posted, the epoch (``reset()`` inside a
delivery ends the drain), the gone rule (``_deleted``; a kernel entry
naming a freed row), strict and non-strict errors, and the counts.

THE STUBS. The ``_DELIVER`` entries of the kinds the cases post
(:data:`KINDS`) are replaced, for the run, by recorders: each delivery is
numbered (1, 2, ...) and records ``["deliver", n, kind, operands]``
(objects by label), then runs the actions the case armed on number `n`.
HIT_PRESENT is not among them: its delivery is observed by
:func:`hit_present_observer` (D5 delivers it natively; R9 holds its body).
Non-strict errors are recorded from the module logger.

THE OBJECTS: ships ``S0``... (equipped, rows live) held by the run, and
``doomed`` ships ``X0``... held only by the run's ``doomed`` table (a
``("free", label)`` op drops the last reference and collects).

OPS (top level and as armed actions): ``("post", kind, label...)`` (a
Python entry), ``("native", kind, label...)`` (a kernel's entry, by mirror
handle), ``("flush", boundary)``, ``("boundary",)``, ``("session_ended",)``,
``("session", [ops])``, ``("scope", [ops])``, ``("reset",)``,
``("delete", label)`` (``objects.broadcast_object_deleted``),
``("free", label)`` (records whether it was freed), ``("raise",)``
(Exception), ``("abort",)`` (BaseException), ``("strict", bool)``,
``("arm", n, [ops])``, ``("probe",)`` (``["probe", counts, size,
deferring]`` where it runs: inside a scope, a session, a delivery).

After every top-level op: ``["state", counts, queue size, deferring()]``.

WHAT A PORT CHANGES: the state reads (:func:`state`) and the observers
(:func:`install`, :func:`hit_present_observer`). C runtime phase 2 Task 10
moved :func:`install`'s stubs onto the drain's TEST-ONLY delivery stub
(native bodies never read ``_DELIVER``); the rows are unchanged. D4's native drain must look
``effect_queue._DELIVER[kind]`` up at DELIVERY time (the stubs replace that
module global for the run), or :func:`install` must re-install the native
drain's delivery table with the stubs for the run and restore it after.
D4 (the drain in C, native/src/host/effect_drain.h) took the first: it reads
``_DELIVER``, ``_strict`` and ``_logger`` on the module at each use; its one
change here is :func:`state`'s queue size, read from the binding (the
``_q`` alias went with ``_PyQueue``).
"""
from __future__ import annotations

from _dauntless_host import handle_of  # noqa: E402 (the native base's handle)
import gc

from tests.helpers import contract_vectors as cv
from tests.helpers import effect_operands
from tests.helpers.effect_operands import OPERANDS
from tests.helpers import ship_members

FORMAT = 1

#: The kinds the stubs replace, by name.
KINDS = ("FIRE_SOUND", "LOOP_STOP", "WEAPON_FIRED", "TRACTOR_STARTED",
         "SHIELD_CROSS", "NEB_ENV", "RAD_ENV", "CLOAK_BEGIN", "COND_WATCH",
         "SUBSYS_EVENT", "ZERO_CROSS", "SPLASH", "WEAPON_HIT")


class DrainRaise(Exception):
    pass


class DrainAbort(BaseException):
    pass


def state():
    import _dauntless_host as _h
    from engine.appc import effect_queue as eq
    return [eq.counts(), _h.combat_effect_size(), eq.deferring()]


class World:
    def __init__(self, mp):
        self.mp = mp
        self.trace = []
        self.labels = cv.Labels()
        self.ships = {}
        self.doomed = {}
        self.armed = {}
        self.n = 0
        self.strict = True

    def obj(self, label):
        if label in self.ships:
            return self.ships[label]
        return self.doomed[label]

    def ship(self, label, keep=True):
        from tests.helpers.sdk_ai_world import _equipped_ship
        ship = _equipped_ship(0.0, 0.0)
        ship.SetName(label)
        self.labels.name(ship, label[0], hold=keep)
        (self.ships if keep else self.doomed)[label] = ship
        return ship

    def operands(self, kind_name, labels):
        """A kind's operands for subject `labels` (ships / their
        subsystems), the rest fixed per layout."""
        from engine.appc import effect_queue as eq
        kind = getattr(eq, kind_name)
        subs = [self.obj(lb) for lb in labels]
        s0 = subs[0]
        if kind_name in ("SHIELD_CROSS",):
            return kind, [s0.GetShieldSubsystem(), 2, 0.25, 0.0]
        if kind_name == "CLOAK_BEGIN":
            return kind, [s0.GetShieldSubsystem()]
        if kind_name == "COND_WATCH":
            return kind, [s0.GetSensorSubsystem(), 0, 1.0, 0.5]
        if kind_name == "SUBSYS_EVENT":
            return kind, [s0.GetSensorSubsystem(), 1]
        if kind_name == "ZERO_CROSS":
            return kind, [s0, s0.GetHull(), True, None]
        if kind_name == "NEB_ENV":
            return kind, [subs[1] if len(subs) > 1 else s0, s0]
        if kind_name == "RAD_ENV":
            return kind, [s0, 0.5, 2.0]
        if kind_name == "WEAPON_HIT":
            return kind, [s0, None, 10.0, 0.0, 1.0, 0.0, False, 0.0, 0.0,
                          0.0, 0.5, None, -1, True]
        if kind_name == "WEAPON_FIRED":
            return kind, [s0, subs[1] if len(subs) > 1 else None]
        if kind_name == "TRACTOR_STARTED":
            return kind, [s0.GetShieldSubsystem(), s0]
        if kind_name == "HIT_PRESENT":
            from engine.appc.math import TGPoint3
            return kind, list(effect_operands.hit_present_operands(
                ship=s0, source=subs[1] if len(subs) > 1 else None,
                point=TGPoint3(1.0, 2.0, 0.5), normal=TGPoint3(0.0, 0.0, 1.0),
                damage=25.0, subsystem=None, absorbed_shields=5.0,
                absorbed_subsystem=0.0, absorbed_hull=20.0,
                sub_transition=None, has_instances=False,
                weapon_type="torpedo", radius=0.15, persist_decal=True,
                allow_structural_wear=True, shield_point=None, tangent=None,
                decal_radius=None, decal_dent=0.0, single_impact=False,
                shield_radius=None))
        return kind, [s0]

    def norm(self, v):
        if hasattr(v, "GetName") and not hasattr(v, "GetShieldSubsystem"):
            ship = getattr(type(v), "_owning_ship", None)
            owner = ship(v) if ship is not None else None
            return [self.labels.get(owner), v.GetName()]
        return cv.norm(v, self.labels)


def hit_present_observer(w):
    """HIT_PRESENT's delivery, observed (review I5): the row is
    ``["deliver", n, "HIT_PRESENT", [ship, source, damage]]``, numbered with
    the stubs' deliveries. Its body is R9's contract, not R8's: delivered
    natively from the drain since D5 (native/src/host/hit_present.h), each
    delivery is seen through the TEST-ONLY presentation observer's
    "hit_present" (the body's inputs), at the same place in the drain. The
    body's audio callout is stubbed for the run, as the deleted recorder
    stood in for the whole body (no sound manager is needed)."""
    from engine.appc import hit_feedback
    from tests.helpers import presentation_observer

    def on(kind, *a):
        if kind != "hit_present":
            return
        kw = a[0]
        w.n += 1
        w.trace.append(["deliver", w.n, "HIT_PRESENT",
                        [w.norm(kw["ship"]), w.norm(kw["source"]),
                         cv.hexf(kw["damage"])]])
    presentation_observer.add(w.mp, on)
    w.mp.setattr(hit_feedback, "_play_audio",
                 lambda severity, point, weapon_type=None: None)


def install(w):
    """The stubs on the drain's TEST-ONLY delivery stub (C runtime phase 2
    Task 10: the subsystem family's kinds are delivered by native bodies,
    which a ``_DELIVER`` replacement no longer reaches): each of
    :data:`KINDS` is recorded and runs its armed actions instead of its
    body; any other kind (HIT_PRESENT) is delivered as usual."""
    from engine.appc import effect_queue as eq
    from tests.helpers.hit_present_spy import stub_every_delivery
    stubbed = {getattr(eq, name): name for name in KINDS}

    def stub(kind, ops):
        name = stubbed.get(kind)
        if name is None:
            return NotImplemented
        w.n += 1
        n = w.n
        w.trace.append(["deliver", n, name, [w.norm(o) for o in ops]])
        actions = w.armed.pop(n, None)
        if actions:
            for a in actions:
                do(w, a)
        return None
    mp = w.mp
    stub_every_delivery(mp, stub)
    hit_present_observer(w)

    class _Log:
        def error(self, msg, *args, **kw):
            exc = kw.get("exc_info")
            w.trace.append(["logged", args[0] if args else None,
                            type(exc).__name__ if exc is not None else None,
                            str(exc) if exc is not None else None])
    mp.setattr(eq, "_logger", _Log())
    mp.setattr(eq, "_strict", lambda modules=None: w.strict)


def do(w, op):
    import _dauntless_host as _h
    from engine.appc import effect_queue as eq
    kind = op[0]
    if kind == "ship":
        w.ship(op[1])
    elif kind == "doomed":
        w.ship(op[1], keep=False)
    elif kind == "post":
        k, ops = w.operands(op[1], op[2:])
        _h.combat_effect_post(k, *ops)
    elif kind == "native":
        k, ops = w.operands(op[1], op[2:])
        layout = OPERANDS.get(k)
        out = []
        for i, v in enumerate(ops):
            if layout is not None and layout[i] in "RH" or (
                    layout is None and not isinstance(v, (int, float))):
                if v is None:
                    out.append(-1)
                else:
                    out.append(handle_of(v))
            else:
                out.append(v)
        if layout is None:
            _h.combat_effect_post_native(k, *out)
        else:
            _h.combat_effect_post_typed(k, layout, *out)
    elif kind == "flush":
        eq.flush(boundary=op[1])
    elif kind == "boundary":
        eq.boundary()
    elif kind == "session_ended":
        eq.session_ended()
    elif kind == "session":
        with eq.session():
            for a in op[1]:
                do(w, a)
    elif kind == "scope":
        with eq.scope():
            for a in op[1]:
                do(w, a)
    elif kind == "reset":
        eq.reset()
    elif kind == "delete":
        from engine.appc.objects import broadcast_object_deleted
        broadcast_object_deleted(w.obj(op[1]))
    elif kind == "free":
        import weakref
        from engine.core import ids
        ship = w.doomed.pop(op[1])
        # The id registry holds every TGObject strongly: the ship and its
        # subsystems leave it, so the last reference is the run's.
        held = [ship, ship.GetHull()] + [
            getattr(ship, g)() for g in ("GetShieldSubsystem",
                                         "GetSensorSubsystem")]
        held += [ship_members.get(ship, a, None) for a in (
            "_phaser", "_torpedo_system", "_impulse_engine_subsystem",
            "_warp_engine_subsystem")]
        for o in held:
            if o is not None and hasattr(o, "GetObjID"):
                ids.unregister(o.GetObjID())
        ref = weakref.ref(ship)
        del ship, held, o
        gc.collect()
        w.trace.append(["freed", op[1], ref() is None])
    elif kind == "raise":
        raise DrainRaise("armed raise %d" % w.n)
    elif kind == "abort":
        raise DrainAbort("armed abort %d" % w.n)
    elif kind == "probe":
        w.trace.append(["probe"] + cv.canon(state()))
    elif kind == "strict":
        w.strict = op[1]
    elif kind == "arm":
        w.armed[op[1]] = op[2]
    else:
        raise ValueError("unknown op %r" % (op,))


def run(mp, ops) -> list:
    from engine.appc import effect_queue as eq
    eq.reset()
    w = World(mp)
    install(w)
    try:
        for op in ops:
            w.trace.append(["op", cv.hexify(list(op))])
            try:
                do(w, op)
            except (Exception, DrainAbort) as e:
                w.trace.append(["raised", type(e).__name__, str(e),
                                list(getattr(e, "__notes__", ()))])
            if op[0] not in ("ship", "doomed", "arm", "strict"):
                w.trace.append(["state"] + cv.canon(state()))
    finally:
        eq.reset()
    return cv.canon(w.trace)


def _ships(*labels):
    return [("ship" if lb[0] == "S" else "doomed", lb) for lb in labels]


CASES = {
    # Delivery order across kinds; a flush outside any scope delivers all;
    # the damage kinds wait for a boundary on a session's (non-boundary)
    # flush and go back, in order, behind what was appended meanwhile.
    "order_and_hold": _ships("S0", "S1") + [
        ("post", "FIRE_SOUND", "S0"), ("post", "SPLASH", "S0"),
        ("post", "SHIELD_CROSS", "S1"), ("post", "ZERO_CROSS", "S1"),
        ("post", "NEB_ENV", "S0", "S1"), ("post", "COND_WATCH", "S0"),
        ("flush", False),
        ("post", "LOOP_STOP", "S1"), ("post", "WEAPON_HIT", "S0"),
        ("session_ended",), ("boundary",)],
    # Nested: a flush inside a delivery delivers only what was appended
    # since (before the outer batch continues), twice deep; a delivery's
    # own posts (no nested flush) go after the batch in the same flush.
    "nested_flush": _ships("S0", "S1") + [
        ("arm", 2, [("post", "RAD_ENV", "S1"), ("post", "SPLASH", "S1"),
                    ("flush", True), ("post", "LOOP_STOP", "S0")]),
        ("arm", 4, [("post", "FIRE_SOUND", "S1"), ("flush", True)]),
        ("arm", 6, [("post", "WEAPON_FIRED", "S0", "S1")]),
        ("post", "FIRE_SOUND", "S0"), ("post", "SPLASH", "S0"),
        ("post", "CLOAK_BEGIN", "S0"), ("post", "SUBSYS_EVENT", "S0"),
        ("boundary",)],
    # A session inside a delivery: its end delivers its own entries there;
    # a session at top level; a scope's exit flushes; posts inside a scope
    # wait (deferring); a session opened inside a scope opens nothing.
    "sessions_and_scopes": _ships("S0", "S1") + [
        ("arm", 1, [("probe",),
                    ("session", [("post", "FIRE_SOUND", "S1"), ("probe",),
                                 ("post", "SPLASH", "S1")]),
                    ("probe",)]),
        ("post", "LOOP_STOP", "S0"), ("post", "RAD_ENV", "S0"),
        ("flush", True),
        ("session", [("post", "FIRE_SOUND", "S0"), ("post", "SPLASH", "S0"),
                     ("post", "TRACTOR_STARTED", "S1")]),
        ("scope", [("post", "WEAPON_FIRED", "S1"), ("probe",),
                   ("session", [("post", "LOOP_STOP", "S1")]),
                   ("post", "ZERO_CROSS", "S1")]),
        ("boundary",)],
    # reset() inside a delivery ends the outer drain: the rest of the
    # batch is dropped; held damage kinds are not re-posted; a reset
    # inside a nested flush ends both.
    "reset_in_delivery": _ships("S0", "S1") + [
        ("arm", 2, [("reset",), ("post", "FIRE_SOUND", "S1")]),
        ("post", "FIRE_SOUND", "S0"), ("post", "LOOP_STOP", "S0"),
        ("post", "SPLASH", "S0"), ("post", "RAD_ENV", "S1"),
        ("boundary",), ("boundary",),
        ("arm", 6, [("post", "LOOP_STOP", "S1"), ("flush", True)]),
        ("arm", 7, [("reset",)]),
        ("post", "SPLASH", "S1"), ("post", "FIRE_SOUND", "S0"),
        ("post", "WEAPON_HIT", "S1"), ("boundary",),
        ("post", "SPLASH", "S0"), ("flush", False),
        ("arm", 9, [("reset",)]), ("post", "FIRE_SOUND", "S0"),
        ("post", "LOOP_STOP", "S1"), ("flush", False), ("boundary",)],
    # The gone rule: a ship deleted before (and by an earlier delivery of
    # the same batch) skips its damage / stage / radiation / cloak kinds
    # but not its weapon or nebula kinds; a kernel entry naming a freed
    # row is skipped at take; a live kernel entry is delivered.
    "gone_rule": _ships("S0", "S1", "X0", "X1") + [
        ("delete", "S1"),
        ("post", "SPLASH", "S1"), ("post", "FIRE_SOUND", "S1"),
        ("post", "SHIELD_CROSS", "S1"), ("post", "NEB_ENV", "S1", "S0"),
        ("post", "RAD_ENV", "S1"), ("post", "CLOAK_BEGIN", "S1"),
        ("boundary",),
        ("arm", 7, [("delete", "S0")]),
        ("post", "FIRE_SOUND", "S0"), ("post", "SPLASH", "S0"),
        ("post", "COND_WATCH", "S0"), ("boundary",),
        ("native", "SPLASH", "X0"), ("native", "SHIELD_CROSS", "X1"),
        ("native", "FIRE_SOUND", "X0"), ("free", "X0"),
        ("native", "RAD_ENV", "X1"), ("boundary",)],
    # HIT_PRESENT in the drain (review I5): held with the other damage
    # kinds on a non-boundary flush and re-posted in order behind what was
    # appended meanwhile; batch order against SPLASH and WEAPON_HIT; the
    # gone rule (a ship deleted before, and one deleted by an earlier
    # delivery of the same batch).
    "hit_present": _ships("S0", "S1", "S2") + [
        ("post", "SPLASH", "S0"), ("post", "HIT_PRESENT", "S1", "S0"),
        ("post", "FIRE_SOUND", "S1"), ("post", "WEAPON_HIT", "S1"),
        ("post", "HIT_PRESENT", "S0", "S1"), ("session_ended",),
        ("post", "LOOP_STOP", "S0"), ("post", "HIT_PRESENT", "S2"),
        ("boundary",),
        ("delete", "S2"), ("arm", 8, [("delete", "S1")]),
        ("post", "HIT_PRESENT", "S2"), ("post", "FIRE_SOUND", "S0"),
        ("post", "HIT_PRESENT", "S1", "S0"), ("post", "WEAPON_HIT", "S0"),
        ("post", "HIT_PRESENT", "S0"), ("boundary",)],
    # Errors: strict (the first raised with each later one noted), then
    # non-strict (logged, the drain goes on); a BaseException propagates
    # out of the drain mid-batch (the rest stays queued); an error inside
    # a scope's body with a delivery error noted on it.
    "errors": _ships("S0", "S1") + [
        ("arm", 2, [("raise",)]), ("arm", 3, [("raise",)]),
        ("post", "FIRE_SOUND", "S0"), ("post", "LOOP_STOP", "S0"),
        ("post", "SPLASH", "S0"), ("post", "RAD_ENV", "S1"), ("boundary",),
        ("strict", False),
        ("arm", 6, [("raise",)]), ("arm", 7, [("raise",)]),
        ("post", "FIRE_SOUND", "S1"), ("post", "LOOP_STOP", "S1"),
        ("post", "NEB_ENV", "S0", "S1"), ("boundary",),
        ("strict", True),
        ("arm", 9, [("abort",)]),
        ("post", "FIRE_SOUND", "S0"), ("post", "LOOP_STOP", "S0"),
        ("post", "SPLASH", "S1"), ("boundary",), ("boundary",),
        ("arm", 12, [("raise",)]),
        ("scope", [("post", "FIRE_SOUND", "S1"), ("raise",)]),
        ("arm", 13, [("raise",)]),
        ("session", [("post", "LOOP_STOP", "S1"), ("raise",)])],
}
