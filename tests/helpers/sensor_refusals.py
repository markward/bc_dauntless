"""A guard for sensor tests: every sensor query the test made was answered
by the native kernel (C runtime phase 2 Task 20, slices 20k-a and 20k-c;
Ruling T20k-1 K-2).

A sensor query (engine/appc/sensor_detection.py, sensor_occlusion.py: C
entry points, native/src/host/sensor_queries.h) is REFUSED, answering False
/ 0.0, when an object it is asked about has no mirror row (a fake, a plain
object, None, a dropped row: ``python_rowless``) or when the kernel cannot
answer (a fake subsystem on a real ship, a plain Nebula, a ship with a set
reference but no list membership, ...: ``refused``). The count is the C
one, so it sees every caller of the rule's entry bodies: the public Python
names, and the native callers that share them (StartFiring's detect gate,
the AI's TargetVisible gate, subsystems_hidden's cloak and concealment
steps).

``no_sensor_refusals`` fails a test in which any of them happened:

    from tests.helpers.sensor_refusals import no_sensor_refusals  # noqa: F401
    pytestmark = pytest.mark.usefixtures("no_sensor_refusals")

A test whose SUBJECT is a refusal says so and is left alone:

    @pytest.mark.expects_sensor_refusal
    def test_a_rowless_object_...

Why (our design): a refusal answers "not detected / not jammed / 0.0", so a
negative assertion over an object the kernel cannot see passes for the wrong
reason. Use real objects with rows and the kernel's test seam
(``_h.sensor_test_set_local_concealment``).

The tally is ``_h.sensor_refusal_totals()``: counted since the process
started and never reset, so a ``reset_counts()`` inside the test (a mission
load does one, and so does ``native_combat.reset()``) hides nothing.

WHAT THE GUARD CANNOT SEE (a green guard does not cover these):

  * the combat kernels' OWN ``can_detect`` calls, which never pass through
    the entry bodies. A refusal there lands in the calling kernel's own
    count, not this tally: K1's pump gate (a ``k1_no_fire`` reason,
    native/src/combat/src/k1_fire_control.cc), K2's beams (its
    "can_detect" refusal, k2_beams.cc) and K3's guidance
    (projectile_geometry.cc). A "did not fire" assertion through the
    held-trigger pump, a beam or a torpedo in flight needs those counts
    checked too (``native_combat.counts()``);
  * ``_dauntless_host.sensor_latched`` on a pair with no row, or a stale
    one: it answers False and counts nothing (such a pair has no latch at
    all).
"""
import contextlib

import pytest

import _dauntless_host as _h

#: The ``sensor_detection.counts()`` keys that mean "not answered".
REFUSALS = ("python_rowless", "refused")


def _totals() -> dict:
    totals = _h.sensor_refusal_totals()
    return {k: totals[k] for k in REFUSALS}


class _Tally:
    """The refusals since the guard began: ``seen`` is read live."""

    def __init__(self) -> None:
        self._start = _totals()

    @property
    def seen(self) -> dict:
        now = _totals()
        return {k: now[k] - self._start[k] for k in REFUSALS}


@contextlib.contextmanager
def watch(expects_refusal: bool = False):
    """The guard itself, around a block: AssertionError at its end if a
    sensor query in it was refused (or, with `expects_refusal`, if none
    was)."""
    tally = _Tally()
    yield tally
    taken = {k: n for k, n in tally.seen.items() if n}
    if expects_refusal:
        assert taken != {}, (
            "marked expects_sensor_refusal, but every sensor query in this "
            "test was answered by the native kernel: drop the mark")
        return
    assert taken == {}, (
        "a sensor query in this test was refused, not answered by the "
        "native kernel (sensor_detection.counts() keys): %r. Use real "
        "objects with rows and _h.sensor_test_set_local_concealment, or "
        "mark the test expects_sensor_refusal if the refusal is its "
        "subject." % (taken,))


@pytest.fixture
def no_sensor_refusals(request):
    marked = request.node.get_closest_marker("expects_sensor_refusal")
    with watch(expects_refusal=marked is not None) as tally:
        yield tally
