"""Set a module flag, constant or dial a native kernel reads, then send it.

The native globals (native_combat._globals: the sensor dials, the cloak and
contest flags, the nebula dials, ...) are PUSHED by each writer
(native_combat.push_globals), not read at use. A test that sets one with
monkeypatch alone changes only what the Python rule sees; the native
answer -- which every registered object gets, there being no switch since
native App layer Stage 3b (spec 2026-11-13 §4.5) -- keeps the old value.
These set the value the way the engine's own writers do: store, then push.

    from tests.helpers.native_push import setattr_pushed, setitem_pushed

    setattr_pushed(monkeypatch, sd, "ENHANCED_SENSOR_CONTEST", False)
    setitem_pushed(monkeypatch, sensor_dials._dials, "sensorless_range_gu",
                   750.0)

monkeypatch's undo at teardown is not pushed; the next test's reset
(tests/conftest.py: configure() pushes the globals again) sends the
restored values. A test that undoes mid-way (monkeypatch.context) calls
``native_combat.push_globals()`` after the block itself.
"""
from engine.appc import native_combat


def setattr_pushed(monkeypatch, target, name, value) -> None:
    monkeypatch.setattr(target, name, value)
    native_combat.push_globals()


def setitem_pushed(monkeypatch, mapping, key, value) -> None:
    monkeypatch.setitem(mapping, key, value)
    native_combat.push_globals()
