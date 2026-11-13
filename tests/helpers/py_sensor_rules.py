"""A fixture making every object row-less to the sensor dispatchers, so the
``_py_*`` rules answer (engine/appc/sensor_detection.py, sensor_occlusion.py).

There is no switch since native App layer Stage 3b (spec
docs/superpowers/specs/2026-11-13-native-app-stage3b-weapons-design.md
§4.5): a sensor query is native whenever both objects have mirror rows, and
the ``_py_*`` rules are the live path for a row-less object (a script-made
object, a plain object, a dropped row) and for a call the kernel cannot
answer. A test pinning one of those rules with a double only Python can see
-- a fake nebula fed through ``contact_index.nebulae_in``, a patched
``concealment_at`` or ``far_tier.field_strength_at`` -- uses this fixture
(our design, Stage 3b Task 6): its real ships then reach the dispatchers as
row-less objects do. Nothing else changes: the mirror stays live, every
other native caller (K1, K2, K3, ...) still sees the rows.

    from tests.helpers.py_sensor_rules import python_sensor_rules  # noqa: F401

    @pytest.mark.usefixtures("python_sensor_rules")
    def test_...

A flag or dial double needs no fixture: set it through
tests/helpers/native_push.py, so the native answer sees it.
"""
import pytest

from engine.appc import native_combat, sensor_detection, sensor_occlusion


class _RowlessToSensors:
    """native_combat as the sensor dispatchers see it: every object
    row-less (``slot`` answers None), everything else the real module."""

    def __init__(self, real) -> None:
        self._real = real

    def slot(self, obj):
        return None

    def __getattr__(self, name):
        return getattr(self._real, name)


@pytest.fixture
def python_sensor_rules(monkeypatch):
    proxy = _RowlessToSensors(native_combat)
    monkeypatch.setattr(sensor_detection, "_nc", proxy)
    monkeypatch.setattr(sensor_occlusion, "native_combat", proxy)
    yield
