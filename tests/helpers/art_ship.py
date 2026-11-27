"""A real ship for an articulation test (checkpoint A sweep A6-4, OD-A4).

Articulation's ship state (the hardpoint leaf, the poses, the transitions)
is a member of an ObjectClass's native record, and the C queries ask the
record: an object that is no ObjectClass has none and is refused. A test
that used to hand them a bare double (a class with GetWorldLocation and two
attributes) builds its ship here instead.

`art_ship(leaf, ...)` returns a `ShipClass` placed at `loc` with rotation
`rot`, its leaf and pose state written through `art_members`.

A test whose double carries more surface than a ship has (a panel's fake, a
list of subsystem doubles, a counter) subclasses `ArtShip`, a `ShipClass`
with nothing added, and calls `super().__init__()` first. C reads the
record whatever the subclass overrides, so a pose that is not the default
(origin, identity, scale 1) goes in through `place`, never only through an
overridden getter.
"""
from engine.appc.ships import ShipClass
from tests.helpers import art_members

_UNSET = art_members._UNSET


class ArtShip(ShipClass):
    """The base of a test double that must be a real ship (its articulation
    state is its native record's). Adds nothing to ShipClass."""


def place(ship, loc=(0.0, 0.0, 0.0), rot=None, scale=None):
    """`ship` at `loc` (x, y, z) with rotation `rot` (a TGMatrix3; None
    leaves it) and `scale` (None leaves it). Returns the ship."""
    ship.SetTranslateXYZ(float(loc[0]), float(loc[1]), float(loc[2]))
    if rot is not None:
        ship.SetMatrixRotation(rot)
    if scale is not None:
        ship.SetScale(float(scale))
    return ship


def give_hull(ship, max_condition, name="Hull"):
    """A real hull subsystem of `max_condition` on `ship` (C reads the
    ship's own hull, never an overridden GetHull). Returns the hull."""
    from engine.appc.subsystems import HullSubsystem
    hull = HullSubsystem(name)
    hull.SetMaxCondition(float(max_condition))
    ship.SetHull(hull)
    return hull


def art_ship(leaf=None, poses=_UNSET, transitions=_UNSET, loc=(0.0, 0.0, 0.0),
             rot=None, name="ArtTest", scale=None, cls=None, rowless=False):
    """A real ship with articulation state.

    leaf         the hardpoint leaf (None: not resolved; "" resolved, no rig)
    poses        {part name: (R rows, t)}, None for absent; unset: untouched
    transitions  {part name: (pose0, state, u, duration)}, likewise
    loc, rot     its world position and rotation (identity when None)
    scale        SetScale's value (None: the default)
    cls          a ShipClass subclass to build (default ShipClass itself)
    rowless      True: the ship's mirror row is forgotten after it is built
                 (tests.helpers.rowless.forget_row: its record is parked)
    """
    cls = ShipClass if cls is None else cls
    assert issubclass(cls, ShipClass), cls
    ship = cls()
    ship.SetName(name)
    place(ship, loc, rot, scale)
    if leaf is not None:
        art_members.set_leaf(ship, leaf)
    if poses is not _UNSET or transitions is not _UNSET:
        art_members.put(ship, poses=poses, transitions=transitions)
    if rowless:
        from tests.helpers.rowless import forget_row
        forget_row(ship)
    return ship


def real_ship_getter(**kw):
    """A `ship_getter` for a panel under test: one real ship (art_ship's
    arguments), handed back on every call, where a test used to hand over
    a bare `object()`."""
    ship = art_ship(**kw)
    return lambda: ship


def _real_object_class():
    from engine.appc.objects import ObjectClass
    return ObjectClass


class RowlessObject(_real_object_class()):
    """The base of a test double that must be a REAL ObjectClass (an Object
    row's registration asks articulation for its leaf, which asks the
    object's native record: Ruling CPA-17 OD-A2) but that the test registers
    ITSELF: it is built like any ObjectClass and the row a live mirror gave
    it is dropped at once (its record parked, nothing written to its
    `__dict__`), so it starts with no row, as the bare native-base double it
    replaces did, though it keeps the record ObjectClass's init made. Adds
    nothing else to ObjectClass."""

    def __init__(self):
        super().__init__()
        drop_row(self)


def drop_row(obj):
    """`obj`'s mirror row forgotten and freed (its record parked; nothing
    is written to its `__dict__`). A no-op with no row."""
    import _dauntless_host as _h
    from engine.appc import native_combat as nc
    h = _h.handle_of(obj)
    if h is None:
        return
    obj.__dict__.pop("_native_pieces_state", None)
    _h.set_index_set_handle(obj, -1)
    _h.combat_row_forget(h)
    _h.part_forget(h)
    nc.defer_free(h)
    nc.drain()
