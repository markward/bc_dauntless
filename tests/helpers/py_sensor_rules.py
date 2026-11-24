"""native_combat as the sensor dispatchers see it when every object is
row-less, so the ``_py_*`` rules answer (engine/appc/sensor_detection.py,
sensor_occlusion.py).

There is no switch since native App layer Stage 3b (spec
docs/superpowers/specs/2026-11-13-native-app-stage3b-weapons-design.md
§4.5): a sensor query is native whenever both objects have mirror rows, and
the ``_py_*`` rules are the live path for a row-less object (a script-made
object, a plain object, a dropped row) and for a call the kernel cannot
answer.

``_RowlessToSensors`` is the "Python" arm of the two native-vs-Python
differentials (tests/unit/test_native_can_detect.py,
tests/integration/test_native_can_detect_differential.py), which patch it
over ``sensor_detection._nc`` / ``sensor_occlusion.native_combat``: their
real ships then reach the dispatchers as row-less objects do. Nothing else
changes: the mirror stays live, every other native caller (K1, K2, K3, ...)
still sees the rows.

No other test uses it (C runtime phase 2 Task 20, slice 20k-a): a sensor
test uses real objects, the kernel's test seam
(tests/helpers/sensor_scene.py) and the ``no_python_sensor_rules`` guard
(tests/helpers/sensor_refusals.py). A flag or dial double goes through
tests/helpers/native_push.py, so the native answer sees it.
"""


class _RowlessToSensors:
    """native_combat as the sensor dispatchers see it: every object
    row-less (``slot`` answers None), everything else the real module."""

    def __init__(self, real) -> None:
        self._real = real

    def slot(self, obj):
        return None

    def __getattr__(self, name):
        return getattr(self._real, name)
