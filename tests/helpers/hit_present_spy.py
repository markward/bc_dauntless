"""HIT_PRESENT's native body, driven and observed from a unit test (native
App layer Stage 9+10 Task D5; native/src/host/hit_present.h).

The deleted ``hit_feedback.dispatch`` was called directly by many unit tests
with spies on ``host_io`` / ``hit_vfx``. The body is native now: it reads the
ship's ROW (its hull, obj_iid, obj_eligible, is_rock, containing set, the
player global) and calls the host's binding bodies in C, so a test drives it
with REAL ships and REAL instance ids and observes it through the TEST-ONLY
presentation observer (presentation_observer.h):

* :func:`present` -- the deleted dispatch's keyword signature: the hit's
  ``ship_instances`` map becomes the session map's door (an owning
  ``TrackedInstances``: each ship row's obj_iid), then HIT_PRESENT is queued
  and delivered at the boundary, as combat.apply_hit hands it over;
* :func:`observe` -- a :class:`Calls` recorder of every native presentation,
  in the shapes the deleted spies captured (``hits`` each HIT_PRESENT's
  inputs, the deleted dispatch's keywords with ``ship_instances`` a bool
  (whether the hit was given a map) and points as TGPoint3s; ``shield_hits`` the
  ``host_io.shield_hit`` arguments, ``spawns`` the ``hit_vfx.spawn``
  keywords with a Severity, ``world_to_body``, ``decals``, ``wear`` /
  ``body_wear`` as ``(args, kwargs)`` of ``host_io.damage_decal_add`` /
  ``hull_damage_add`` / ``hull_damage_add_body``);
* :func:`iids` -- a fixture making real headless InstanceIds (no model
  needed: the mesh queries' pose math answers for any live instance),
  destroyed when the test ends.

A TEST helper. Our design.
"""
from __future__ import annotations

import contextlib

import pytest

import _dauntless_host as _h


class Calls:
    """What the native body presented, in order, by kind."""

    def __init__(self):
        self.order = []
        self.hits = []
        self.shield_hits = []
        self.spawns = []
        self.world_to_body = []
        self.decals = []
        self.wear = []
        self.body_wear = []

    def _on(self, kind, *a):
        from engine.appc.hit_feedback import Severity
        from engine.appc.math import TGPoint3
        self.order.append(kind)
        if kind == "hit_present":
            kw, sp_is_point = a
            kw = dict(kw)
            point = TGPoint3(*kw["point"])
            kw["point"] = point
            for k in ("normal", "tangent"):
                kw[k] = None if kw[k] is None else TGPoint3(*kw[k])
            kw["shield_point"] = (point if sp_is_point else
                                  None if kw["shield_point"] is None
                                  else TGPoint3(*kw["shield_point"]))
            self.hits.append(kw)
        elif kind == "hit_shield":
            iid, point, _rel, rgba, intensity, radius = a
            self.shield_hits.append({
                "instance_id": iid, "point": point, "rgba": tuple(rgba),
                "intensity": intensity, "radius": radius})
        elif kind == "hit_vfx":
            (position, normal, severity, iid, body_point, body_normal,
             weapon_kind, spark_count, pset) = a
            self.spawns.append({
                "position": TGPoint3(*position),
                "normal": None if normal is None else TGPoint3(*normal),
                "severity": Severity(severity), "instance_id": iid,
                "body_point": body_point, "body_normal": body_normal,
                "weapon_kind": weapon_kind, "spark_count": spark_count,
                "pSet": pset})
        elif kind == "world_to_body":
            self.world_to_body.append(a)
        elif kind == "damage_decal_add":
            (iid, point, normal, radius, intensity, wclass, t, tangent,
             dent) = a
            self.decals.append(((iid, point, normal, radius, intensity,
                                 wclass, t),
                                {"world_tangent": tangent, "dent": dent}))
        elif kind == "hull_damage_add":
            self.wear.append((a, {}))
        elif kind == "hull_damage_add_body":
            self.body_wear.append((a, {}))


def observe(mp) -> Calls:
    """A :class:`Calls` fed by the presentation observer until `mp` undoes."""
    from tests.helpers import presentation_observer
    calls = Calls()
    presentation_observer.add(mp, calls._on)
    return calls


@pytest.fixture
def iids():
    """A factory fixture (import it into the test module): ``iids()`` a live
    headless InstanceId, every one destroyed when the test ends."""
    made = []

    def make():
        iid = _h.create_instance(0)
        made.append(iid)
        return iid
    yield make
    for iid in made:
        _h.destroy_instance(iid)


def ship(name="Ship", x=0.0, y=0.0):
    """A real equipped ship (stock hardpoint, Object row)."""
    from tests.helpers.sdk_ai_world import _equipped_ship
    s = _equipped_ship(x, y)
    s.SetName(name)
    return s


def present(*, ship, source=None, point, normal=None, damage,
            subsystem=None, absorbed_shields=0.0, absorbed_subsystem=0.0,
            absorbed_hull=0.0, sub_transition=None, ship_instances=None,
            weapon_type=None, radius=0.0, persist_decal=True,
            allow_structural_wear=True, tangent=None, decal_radius=None,
            decal_dent=0.0, shield_point=None, single_impact=False,
            shield_radius=None) -> None:
    """The deleted hit_feedback.dispatch's call, made the way a hit is now:
    `ship_instances` (when given) written to the rows through an owning
    map, HIT_PRESENT queued, then the boundary."""
    from engine.appc import effect_queue as eq
    from tests.helpers import fake_instances
    from tests.helpers.effect_operands import hit_present_operands
    if ship_instances is not None:
        fake_instances.make(dict(ship_instances))
    _h.combat_effect_post(eq.HIT_PRESENT, *hit_present_operands(
        ship=ship, source=source, point=point, normal=normal, damage=damage,
        subsystem=subsystem, absorbed_shields=absorbed_shields,
        absorbed_subsystem=absorbed_subsystem, absorbed_hull=absorbed_hull,
        sub_transition=sub_transition,
        has_instances=ship_instances is not None, weapon_type=weapon_type,
        radius=radius, persist_decal=persist_decal,
        allow_structural_wear=allow_structural_wear,
        shield_point=shield_point, tangent=tangent,
        decal_radius=decal_radius, decal_dent=decal_dent,
        single_impact=single_impact, shield_radius=shield_radius))
    eq.boundary()


def set_player(ship) -> None:
    """The current game's player (the player_handle global the camera kick
    reads), through the pushing door; None: no game."""
    from engine.core.game import Game, _set_current_game
    if ship is None:
        _set_current_game(None)
        return
    g = Game()
    g.SetPlayer(ship)
    _set_current_game(g)


def mark_eligible(*ships) -> None:
    """The ships' rows marked eligible as K4's verdict marks them
    (damage_eligibility.reset() clears them)."""
    from engine.appc import damage_eligibility
    from engine.appc import native_combat as nc
    damage_eligibility.set_current(id(s) for s in ships)
    # The K4 driver's marks (C since T20 slice 20-I2b).
    _h.test_k4_mark([nc._h.handle_of(s) for s in ships])


class _Presented:
    def __init__(self, calls):
        self.calls = calls

    @property
    def called(self):
        return bool(self.calls.hits)

    @property
    def call_args_list(self):
        return list(self.calls.hits)


@contextlib.contextmanager
def presented():
    """``with presented() as p:`` -- p.called: a HIT_PRESENT was delivered
    inside the block (its body ran natively); p.calls: the :class:`Calls`.
    The stand-in for the deleted ``patch("...hit_feedback.dispatch")``."""
    with pytest.MonkeyPatch.context() as mp:
        yield _Presented(observe(mp))


class _TestBodyGuard:
    """Detaches the effect drain's TEST-ONLY body when a MonkeyPatch puts
    `attached` back to None (its undo)."""

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)
        if name == "attached" and value is None:
            _h.effect_drain_set_test_body()


_GUARD = _TestBodyGuard()
_GUARD.attached = None


def stub_hit_present(mp, fn) -> None:
    """For a test that stubs every delivery (``effect_queue._DELIVER``):
    HIT_PRESENT's production body is native (Stage 9+10 Task D5) and never
    reads ``_DELIVER``, so its stand-in goes on the drain's TEST-ONLY body
    (``effect_drain_set_test_body(HIT_PRESENT, fn)``: fn(*operands) instead
    of the body), detached when `mp` undoes (the production body comes
    back)."""
    from engine.appc import effect_queue as eq
    mp.setattr(_GUARD, "attached", fn)
    _h.effect_drain_set_test_body(eq.HIT_PRESENT, fn)


class _DeliveryLogGuard:
    """Turns the drain's TEST-ONLY delivery log off when a MonkeyPatch puts
    `on` back to None (its undo)."""

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)
        if name == "on" and value is None:
            _h.effect_drain_set_delivery_log()


_LOG_GUARD = _DeliveryLogGuard()
_LOG_GUARD.on = None


def on_delivery(mp, fn) -> None:
    """``fn(kind name, operands)`` before every effect-queue delivery, native
    bodies included, until `mp` undoes (the drain's TEST-ONLY delivery log
    given a callable)."""
    mp.setattr(_LOG_GUARD, "on", fn)
    _h.effect_drain_set_delivery_log(fn)


def log_deliveries(mp) -> list:
    """Every effect-queue delivery from now until `mp` undoes, as (kind
    name, operands) in delivery order -- native bodies included (C runtime
    phase 2 Task 10: the subsystem family's deliveries are C, so wrapping
    ``effect_queue._DELIVER`` no longer sees them): the drain's TEST-ONLY
    delivery log (``effect_drain_set_delivery_log``)."""
    log = []
    mp.setattr(_LOG_GUARD, "on", log)
    _h.effect_drain_set_delivery_log(log)
    return log


class _StubAllGuard:
    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)
        if name == "on":
            # The undo puts the previous stub (or none) back in C too.
            if value is None:
                _h.effect_drain_stub_deliveries()
            else:
                _h.effect_drain_stub_deliveries(value)


_STUB_GUARD = _StubAllGuard()
_STUB_GUARD.on = None


def stub_every_delivery(mp, fn) -> None:
    """Every effect-queue delivery is ``fn(kind, operands)`` instead, native
    bodies included, until `mp` undoes (the drain's TEST-ONLY
    ``effect_drain_stub_deliveries``; C runtime phase 2 Task 10: replacing
    ``effect_queue._DELIVER`` no longer reaches the native bodies). A `fn`
    returning ``NotImplemented`` lets that entry be delivered as usual. A stub
    already installed is chained after `fn` (it sees what `fn` lets pass),
    so two spies compose (C runtime phase 2 Task 11)."""
    prev = _STUB_GUARD.on
    if prev is not None:
        def chained(kind, ops, _fn=fn, _prev=prev):
            r = _fn(kind, ops)
            return _prev(kind, ops) if r is NotImplemented else r
        stub = chained
    else:
        stub = fn
    mp.setattr(_STUB_GUARD, "on", stub)
    _h.effect_drain_stub_deliveries(stub)


class _FireSound:
    fn = None
    installed = False


_FIRE_SOUND = _FireSound()


def on_fire_sound(mp, fn) -> None:
    """A bank's fire sound (the FIRE_SOUND delivery, native since C runtime
    phase 2 Task 11) is ``fn(bank)`` instead, until `mp` undoes; `fn` None
    puts the real delivery back. ``play_fire_sound(bank)`` inside `fn` is the
    real one. One stub (chained with any other) reads the current `fn`."""
    from engine.appc import effect_queue as eq
    mp.setattr(_FIRE_SOUND, "fn", fn)
    if _STUB_GUARD.on is None or not _FIRE_SOUND.installed:
        def stub(kind, ops):
            f = _FIRE_SOUND.fn
            if kind != eq.FIRE_SOUND or f is None:
                return NotImplemented
            f(ops[0])
            return None
        mp.setattr(_FIRE_SOUND, "installed", True)
        stub_every_delivery(mp, stub)


def play_fire_sound(bank) -> None:
    """The real FIRE_SOUND delivery for `bank`, now (from inside a stub)."""
    from engine.appc import effect_queue as eq
    _h.effect_deliver_now(eq.FIRE_SOUND, bank)
