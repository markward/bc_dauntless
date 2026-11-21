"""The contact distances' recorder (native App layer Stage 11+12, Task 0,
R5; spec docs/superpowers/specs/2026-11-20-native-app-stage11-12-design.md
§8 E2 and §9 R5).

``tests/fixtures/contact_refresh_vectors.json.gz`` is today's
``engine.appc.perception.refresh_distances(contacts, observer)`` over
scripted scenes (:data:`CASES`) built in-process (no mission). Each frame:
the scene's beat (moves, a ship leaving the set, the observer leaving
every set, ...), then ONE call, its input the previous frame's output as
the host's per-frame pump feeds it (``host_loop``: ``menu.contacts()`` ->
``refresh_distances``).

Per frame (:func:`observe_call`): whether the tuple returned IS the one
passed (``"same"`` / ``"new"``), then per record in order: the ship by
label, ``surface_gu`` by ``float.hex()``, the four flags, and whether the
record IS the one passed at that position (``"same"``) or a new record
(``"new"``; ``dataclasses.replace``'s, equal in every other field).

Objects by label in creation order (``O0``, ``O1``, ...; their BC names
in a header). Recorded by ``python -m tests.helpers.contact_refresh_scenes
--record``; a moved vector is BLOCKED after Task 0 (diagnose, then Mark
rules), never re-recorded.
"""
from __future__ import annotations

import App

from tests.helpers import contract_vectors as cv

FORMAT = 1


class World:
    def __init__(self):
        self.labels = cv.Labels()
        self.names = {}
        self.contacts = ()
        self.observer = None

    def label(self, obj, name):
        lab = self.labels.name(obj, "O")
        self.names[lab] = name
        return obj


def make_set(name):
    from engine.appc.sets import SetClass_Create
    s = SetClass_Create()
    App.g_kSetManager.AddSet(s, name)
    return s


def ship(w, pSet, name, pos, radius=1.0):
    from engine.appc.ships import ShipClass_Create
    s = ShipClass_Create(name)
    s.SetRadius(radius)
    s.SetTranslateXYZ(*pos)
    pSet.AddObjectToSet(s, name)
    return w.label(s, name)


def planet(w, pSet, name, pos, radius):
    from engine.appc.planet import Planet_Create
    p = Planet_Create(radius, "")
    p.SetTranslateXYZ(*pos)
    pSet.AddObjectToSet(p, name)
    return w.label(p, name)


def contact(obj, k):
    """A record as perceived_by builds one; the flags vary by position `k`
    so a field copied wrong shows."""
    from engine.appc.perception import Contact
    return Contact(ship=obj, surface_gu=1000.0 + k,
                   perceivable=bool(k % 2 == 0), targetable=bool(k % 3 != 1),
                   subsystems_targetable=bool(k % 4 != 2),
                   identified=bool(k % 5 != 3))


def observe_call(w, given, got) -> dict:
    """THE contacts observer (spec §9 R5): one refresh call's result
    against what it was given. E2 forwards ``refresh_distances`` to
    ``_h.contacts_refresh``; the observer is unchanged (it reads the
    records)."""
    rows = []
    for k, c in enumerate(got):
        same = k < len(given) and c is given[k]
        rows.append([w.labels.get(c.ship), float(c.surface_gu).hex(),
                     bool(c.perceivable), bool(c.targetable),
                     bool(c.subsystems_targetable), bool(c.identified),
                     "same" if same else "new"])
    return {"tuple": "same" if got is given else "new", "records": rows}


#: The production step :func:`drive_frame` mirrors: (module, function,
#: production text, driver text). engine/host_loop.py ``_pump_contacts``
#: at 83a917154 :9602 (the frame that does not rebuild the records). Not
#: mirrored: the rebuild branch (``_rebuild_contacts``) and the menu's
#: ``set_contact_distances`` store; the recorder feeds the next frame the
#: records returned, which is what that store hands back.
PRODUCTION_STEPS = (
    ("engine.host_loop", "_pump_contacts",
     "perception.refresh_distances(menu.contacts(), player)",
     "perception.refresh_distances(given, w.observer)"),
)
NESTED_STEPS = ()


def drive_frame(w, frame, beat):
    """THE frame driver (review I4): the scene's beat, then the one
    production step (guarded against production); the frame's row."""
    from engine.appc import perception
    if beat is not None:
        beat(w, frame)
    given = w.contacts
    got = perception.refresh_distances(given, w.observer)
    row = {"frame": frame}
    row.update(observe_call(w, given, got))
    w.contacts = got
    return row


def run(mp, case):
    """Today's rows for `case` (a :data:`CASES` value): a names header,
    then one row per frame."""
    build, frames = case
    w = World()
    rows = []
    try:
        beat = build(w)
        for f in range(frames):
            rows.append(drive_frame(w, f, beat))
    finally:
        App.g_kSetManager.ClearRenderedSet()
        App.g_kSetManager.DeleteAllSets()
    return [{"names": dict(w.names)}] + rows


# ── The scenes ───────────────────────────────────────────────────────────────

def _fleet(w):
    """An observer among ships (one inside its own radius: surface 0.0, one
    huge), a planet (no ship: its record kept), a ship in another set (kept),
    then: everyone moves, a ship leaves the set (its record kept from then
    on), it comes back (re-measured), the observer moves."""
    a = make_set("A")
    b = make_set("B")
    obs = ship(w, a, "Player", (0.0, 0.0, 0.0), radius=2.0)
    w.observer = obs
    alpha = ship(w, a, "Alpha", (10.0, 0.0, 0.0), radius=1.0)
    big = ship(w, a, "Big", (30.0, 4.0, 0.0), radius=80.0)
    far = ship(w, a, "Far", (0.0, 2000.0, -300.0), radius=3.5)
    haven = planet(w, a, "Haven", (500.0, 0.0, 0.0), 120.0)
    other = ship(w, b, "Elsewhere", (5.0, 0.0, 0.0), radius=1.0)
    w.contacts = tuple(contact(o, k) for k, o in enumerate(
        (alpha, big, far, haven, other, obs)))

    def beat(w, f):
        alpha.SetTranslateXYZ(10.0 + 3.0 * f, 0.5 * f, 0.0)
        big.SetTranslateXYZ(30.0 + 2.0 * f, 4.0, 1.0)
        far.SetTranslateXYZ(0.1 * f, 2000.0 - 7.0 * f, -300.0)
        if f == 3:
            a.RemoveObjectFromSet("Alpha")
        if f == 5:
            a.AddObjectToSet(alpha, "Alpha")
        if f >= 6:
            obs.SetTranslateXYZ(-1.0 * f, 2.0, 0.25 * f)
    return beat


def _no_observer(w):
    """The early returns: no observer, no records, an observer in no set
    (the tuple passed comes back), then the observer placed in a set."""
    a = make_set("A")
    from engine.appc.ships import ShipClass_Create
    obs = w.label(ShipClass_Create("Player"), "Player")
    alpha = ship(w, a, "Alpha", (10.0, 0.0, 0.0))
    records = (contact(alpha, 0), contact(obs, 1))

    def beat(w, f):
        if f == 0:
            w.observer, w.contacts = None, records
        if f == 1:
            w.observer, w.contacts = obs, ()
        if f == 2:
            w.contacts = records
        if f == 3:
            a.AddObjectToSet(obs, "Player")
    return beat


def _rowless(w):
    """A ship with no mirror row (a test's forget_row) among the measured
    ones."""
    from tests.helpers.rowless import forget_row
    a = make_set("A")
    obs = ship(w, a, "Player", (0.0, 0.0, 0.0))
    w.observer = obs
    ghost = ship(w, a, "Ghost", (20.0, 0.0, 0.0), radius=4.0)
    alpha = ship(w, a, "Alpha", (-20.0, 0.0, 0.0), radius=1.5)
    w.contacts = (contact(ghost, 0), contact(alpha, 1))

    def beat(w, f):
        if f == 1:
            forget_row(ghost)
        ghost.SetTranslateXYZ(20.0 + f, 0.0, 0.0)
    return beat


#: name -> (build(world) -> beat, frames).
CASES = {
    "fleet": (_fleet, 9),
    "no_observer": (_no_observer, 5),
    "rowless": (_rowless, 3),
}


if __name__ == "__main__":
    import sys
    sys.exit(cv.run_recorder("tests/unit/test_contact_refresh_vectors.py",
                             "contact_refresh_vectors.json.gz", sys.argv[1:]))
