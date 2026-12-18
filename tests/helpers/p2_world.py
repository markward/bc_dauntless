"""What the C runtime phase 2 contract recorders for Tracks 4-6 share
(phase 2, Task 3; plan docs/superpowers/plans/2026-11-21-c-runtime-phase2-
native-objects.md): a stock world in one set, ticked by the game's own
loop, with every event post recorded.

* :class:`World` -- a set, the labels, the event spy (tests/helpers/
  p2_surface.Events, with this file's payload list :data:`PAYLOAD`), the
  game clock pinned, a current Game with an optional player, and
  :meth:`World.tick`: ``GameLoop.tick()`` (the timers, the AI, the warp
  states, the motion stage, the subsystem stage, the tick boundary: the
  headless harness's whole sim tick).
* :func:`pose` -- an object's App pose answers (location, rotation,
  velocity, angular velocity).
* :func:`probe` -- private state with no App getter, through
  tests/helpers/state_probe.read only (None when absent).

The event payload is a FIXED getter list per event type (App ``ET_*``
name), never "whatever the event's class defines": Task 8 moves the event
classes. Every recorder built on it observes events through the
``App.g_kEventManager.AddEvent`` spy: its SEAMS -- BINDING docstring binds
every task whose code posts an observed event to post through that
attribute (looked up at call time) or repoint the spy in the same commit.
A TEST helper. Our design.
"""
from __future__ import annotations

import App

from tests.helpers import contract_vectors as cv
from tests.helpers import p2_surface as ps
from tests.helpers import state_probe

#: An event's payload getters by event type (App ``ET_*`` name), on top of
#: p2_surface.EVENT_PAYLOAD's.
PAYLOAD = dict(ps.EVENT_PAYLOAD)
PAYLOAD.update({
    "ET_IN_SYSTEM_WARP": ("GetBool",),
    "ET_SENSORS_SHIP_FAR_PROXIMITY": ("GetBool",),
    "ET_SENSORS_SHIP_NEAR_PROXIMITY": ("GetBool",),
    "ET_AI_CONDITION_CHANGED": ("GetInt",),
    "ET_ENTERED_SET": ("GetCString",),
    "ET_EXITED_SET": ("GetCString",),
    "ET_OBJECT_GROUP_OBJECT_ENTERED_SET": ("GetObjPtr",),
    "ET_OBJECT_GROUP_OBJECT_EXITED_SET": ("GetObjPtr",),
    "ET_OBJECT_DELETED": ("GetObjPtr",),
})

T0 = 100.0


def payload(evt, labels) -> list:
    """`evt`'s payload: the :data:`PAYLOAD` getters of its type."""
    by_type = {ps.public(App, n): g for n, g in PAYLOAD.items()
               if isinstance(ps.public(App, n, None), int)}
    out = []
    for g in by_type.get(int(evt.GetEventType()), ()):
        if g == "points":
            out.append(["points", [ps.enc(evt.GetPoint(i), labels)
                                   for i in range(evt.GetNumPoints())]])
        else:
            out.append([g, ps.call_getter(evt, g, (), labels)])
    return out


def event_names() -> dict:
    """App event type int -> ``ET_*`` name (the names a check reads)."""
    out = {}
    for n in dir(App):
        if n.startswith("ET_"):
            v = ps.public(App, n, None)
            if isinstance(v, int) and v not in out:
                out[v] = n
    return out


class World:
    """One set of stock objects, ticked by the game's own loop (module
    doc). `player`: the ship made the current game's player."""

    def __init__(self, mp, set_name="P2W", clock=True):
        from engine.core.game import Episode, Game, Mission, _set_current_game
        self.mp = mp
        self.labels = cv.Labels()
        if set_name is not None:
            self.set = App.SetClass_Create()
            App.g_kSetManager.AddSet(self.set, set_name)
            self.labels.name(self.set, set_name)
        else:
            self.set = None
        self.events = ps.Events(mp, self.labels,
                                extra=lambda evt: payload(evt, self.labels))
        if clock:
            from tests.helpers import game_clock
            self.clock = game_clock.pin(mp, T0)
        game = Game()
        episode = Episode()
        mission = Mission()
        episode.SetCurrentMission(mission)
        game.SetCurrentEpisode(episode)
        _set_current_game(game)
        self.game = game
        self.loop = None
        self.ships = {}

    def ship(self, kind, name, at=(0.0, 0.0, 0.0), pset=None):
        """A stock ship (loadspacehelper.CreateShip's way, p2_surface) in
        `pset` (default: the world's set) at `at`, labelled by `name`, its
        subsystems ``<name>/<subsystem>``."""
        ship = ps.create_ship(kind, name)
        ship.SetTranslateXYZ(*at)
        (pset or self.set).AddObjectToSet(ship, name)
        self.ships[name] = ship
        self.label_ship(ship, name)
        return ship

    def label_ship(self, ship, name):
        if self.labels.get(ship, False) is False:
            self.labels.name(ship, name)
        for sub in ps.tree(ship):
            if self.labels.get(sub, False) is False:
                self.labels.name(sub, "%s/%s" % (name, sub.GetName()))

    def set_player(self, ship):
        self.game.SetPlayer(ship)

    def tick(self, n=1):
        """`n` whole sim ticks: ``GameLoop.tick()`` (module doc)."""
        from engine.core.loop import GameLoop
        if self.loop is None:
            self.loop = GameLoop()
        for _ in range(n):
            self.loop.tick()

    def now(self):
        return App.g_kUtopiaModule.GetGameTime()

    def take(self):
        return self.events.take()

    def close(self):
        from engine.core.game import _set_current_game
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
        _set_current_game(None)


def pose(obj, labels=None) -> list:
    """`obj`'s App pose answers: location, rotation, velocity, angular
    velocity."""
    return [ps.call(obj, "GetWorldLocation", (), labels),
            ps.call(obj, "GetWorldRotation", (), labels),
            ps.call(obj, "GetVelocityTG", (), labels),
            ps.call(obj, "GetAngularVelocityTG", (), labels)]


def probe(obj, names, labels=None) -> list:
    """``[name, value]`` for each private field `names` through
    tests/helpers/state_probe.read (None when absent)."""
    return [[n, ps.enc(state_probe.read(obj, n, None), labels)]
            for n in names]


def tg(x, y, z):
    p = App.TGPoint3()
    p.SetXYZ(float(x), float(y), float(z))
    return p
