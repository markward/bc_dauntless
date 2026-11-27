"""A fixture making the native combat mirror live for a test, on a clean
reset (fire control native only, Task 3: a tractor's decisions and its
force are native only, M4; every kernel is native since Stage 3b).

    from tests.helpers.native_on import native_combat_on  # noqa: F401
    pytestmark = pytest.mark.usefixtures("native_combat_on")

Skips without the bindings. reset() keeps the mirror live (Stage 7a), so
this only clears the counts and caches and pushes the globals again.
"""
import pytest

from engine.appc import native_combat as nc



@pytest.fixture
def native_combat_on():
    if not (not nc.missing_bindings()):
        pytest.skip("native combat bindings not built")
    nc.reset()
    nc.configure({})
    assert nc._h.combat_live()
    yield
    nc.reset()
