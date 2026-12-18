"""Step one ship's articulation by the native step, through the live mirror
(native App layer Stage 3e, Task 11).

The Python per-ship articulation step (``articulation.tick_ship``) is
deleted: the game swings every rigged ship's parts in the subsystem stage's
articulation piece (articulation_step.cc), held to its frozen Python
copy's recorded fight (tests/fixtures/fight_articulation_vectors.json.gz).
A unit test that drove the Python
step drives the native one here instead:

* ``install_rig(leaf, parts)`` (undone by ``restore_rigs``), or the
  ``rig_store`` fixture's ``install(leaf, parts)`` (undone at teardown),
  registers a rig for `leaf` in the per-leaf store
  (``articulated_part.restore``, which pushes it to C++); ``rigged_ship``
  makes a registered ``ShipClass`` with that leaf (``_articulation_leaf``
  is pushed on write);
* ``step_articulation(ship, dt)`` runs the native subsystem stage over that
  one ship (tests/helpers/subsystem_stage.py ``tick_subsystems``): its
  articulation piece last, then what the stage does after the walk for a
  ship whose parts moved (part_slots.h's after-step, ``pose_sink.notify``;
  the deleted ``nc.art_after_step``).

The state a part heads for is the native ``state_for``: the dev override
when one is set, else warp, the player's alert level, an NPC's has-target
bit. A test that drove ``tick_ship`` with a patched ``state_for`` sets the
state with ``articulation.set_dev_override`` instead (the forced state is
taken before ``state_for``, in the native step as in the deleted Python
one), and releases it after (the ``rig`` fixture's teardown does).
"""
import pytest

from engine.core.loop import TICK_DELTA
from tests.helpers import art_members


def install_rig(leaf, parts) -> dict:
    """Register `parts` (ArticulatedPartProperty, rig order) for `leaf`;
    returns the store's previous contents for ``restore_rigs``."""
    from engine.appc import articulated_part
    snap = articulated_part.snapshot()
    articulated_part.restore({**snap, str(leaf).lower(): tuple(parts)})
    return snap


def restore_rigs(snap) -> None:
    from engine.appc import articulated_part, articulation
    articulation.set_dev_override(None)
    articulated_part.restore(snap)


@pytest.fixture
def rig_store():
    """``install(leaf, parts)``; every rig installed, and the dev override,
    are undone at teardown."""
    snaps = []

    def install(leaf, parts):
        snaps.append(install_rig(leaf, parts))
    yield install
    if snaps:
        restore_rigs(snaps[0])
    else:
        from engine.appc import articulation
        articulation.set_dev_override(None)


def rigged_ship(leaf, name="Rigged"):
    """A registered ShipClass whose hardpoint leaf is `leaf`."""
    from engine.appc.ships import ShipClass_Create
    ship = ShipClass_Create(name)
    art_members.set_leaf(ship, str(leaf).lower())
    return ship


def step_articulation(ship, dt: float = TICK_DELTA) -> None:
    """One native subsystem stage of `dt` over `ship` alone (module
    docstring); fails if the stage skipped a piece or refused the ship's
    articulation (a refused ship holds its pose, so a test asserting that
    it holds still could otherwise pass by stepping nothing)."""
    from engine.appc import native_subsystems
    from tests.helpers.subsystem_stage import tick_subsystems
    before = native_subsystems.articulation_refusals()
    tick_subsystems([ship], dt)
    after = native_subsystems.articulation_refusals()
    refused = {k: n - before.get(k, 0) for k, n in after.items()
               if n != before.get(k, 0)}
    if refused:
        raise AssertionError(
            "the native articulation step refused the ship: %r" % (refused,))


#: The part of ``state_rig``: a distinct, non-identity pose per state.
STATE_PART = "state probe"


def state_rig():
    """A one-part rig whose four state poses all differ (and none is the
    NIF pose), so the state a ship's parts head for is readable from its
    transition record (``native_state``)."""
    from engine.appc import articulated_part
    part = articulated_part.ArticulatedPartProperty_Create(STATE_PART)
    for i, state in enumerate(articulated_part.STATES):
        part.SetStatePose(state, 0.0, 0.0, 0.0, 10.0 * (i + 1), 0.0, 0.0)
    return part


def native_state(ship) -> str:
    """The state the NATIVE articulation step heads `ship`'s parts for
    (its ``state_for``), for a ship whose leaf carries ``state_rig``: its
    parts are snapped home (``force_pose(ship, None)``), one native step of
    a microsecond starts a transition, and its record names the state."""
    from engine.appc import articulation
    articulation.force_pose(ship, None)
    step_articulation(ship, 1e-6)
    return articulation.transitions_of(ship)[STATE_PART][1]
