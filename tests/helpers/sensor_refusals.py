"""A guard for sensor tests: every sensor query the test made was answered
by the native kernel (C runtime phase 2 Task 20, slice 20k-a; Ruling T20k-1
K-2).

A sensor query (engine/appc/sensor_detection.py, sensor_occlusion.py) is
native when every object it is asked about has a mirror row. It is NOT when
an object is row-less (a fake, a plain object, None, a dropped row), an
optional number is an int or a bool, the call is made inside a Python probe
walk, or the kernel raises ValueError (a fake subsystem on a real ship, a
plain Nebula, ...). ``sensor_detection.counts()`` counts each of those.

``no_python_sensor_rules`` fails a test in which any of them happened:

    from tests.helpers.sensor_refusals import no_python_sensor_rules  # noqa: F401
    pytestmark = pytest.mark.usefixtures("no_python_sensor_rules")

A test whose SUBJECT is one of those cases says so and is left alone:

    @pytest.mark.expects_sensor_refusal
    def test_a_rowless_object_...

Why (our design): a test double the kernel cannot see -- a fake nebula fed
through ``contact_index.nebulae_in``, a patched ``concealment_at`` -- changes
no native answer, so a "not detected" assertion over it can pass for the
wrong reason. Use real objects and the kernel's test seam
(``_h.sensor_test_set_local_concealment``) instead.

The count is kept apart from ``sensor_detection._COUNTS``' own values, so a
``reset_counts()`` inside the test (a mission load does one) hides nothing.
"""
import contextlib

import pytest

from engine.appc import sensor_detection, sensor_occlusion

#: The ``sensor_detection.counts()`` keys that mean "not the native kernel".
REFUSALS = ("python_rowless", "python_args", "python_probe_walk",
            "fallbacks_valueerror")


class _Tally(dict):
    """sensor_detection._COUNTS for one test: the same counts, plus every
    increment of a REFUSALS key remembered whatever is reset later."""

    def __init__(self, counts) -> None:
        super().__init__(counts)
        self.seen = dict.fromkeys(REFUSALS, 0)

    def __setitem__(self, key, value) -> None:
        if key in self.seen and value > self.get(key, 0):
            self.seen[key] += value - self.get(key, 0)
        super().__setitem__(key, value)


@contextlib.contextmanager
def watch(monkeypatch, expects_refusal: bool = False):
    """The guard itself, around a block: AssertionError at its end if a
    sensor query in it was not the native kernel's (or, with
    `expects_refusal`, if every one was)."""
    tally = _Tally(sensor_detection._COUNTS)
    monkeypatch.setattr(sensor_detection, "_COUNTS", tally)
    monkeypatch.setattr(sensor_occlusion, "_COUNTS", tally)
    yield tally
    taken = {k: n for k, n in tally.seen.items() if n}
    if expects_refusal:
        assert taken != {}, (
            "marked expects_sensor_refusal, but every sensor query in this "
            "test was answered by the native kernel: drop the mark")
        return
    assert taken == {}, (
        "a sensor query in this test was not answered by the native kernel "
        "(sensor_detection.counts() keys): %r. Use real objects with rows "
        "and _h.sensor_test_set_local_concealment, or mark the test "
        "expects_sensor_refusal if the refusal is its subject." % (taken,))


@pytest.fixture
def no_python_sensor_rules(request, monkeypatch):
    marked = request.node.get_closest_marker("expects_sensor_refusal")
    with watch(monkeypatch, expects_refusal=marked is not None) as tally:
        yield tally
