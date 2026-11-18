"""Every native entry needs the mirror configured first (native App layer
Stage 7a, Task 3; spec 2026-11-17-native-app-stage7a-configure-first-design.md
§2.4; our design).

configure() runs in setup_sdk, before the first load, so no entry makes the
mirror live itself any more (the lazy go-live is gone) and none quietly runs
a Python body instead (the damage arms' "refused before configure"): a call
before configure() raises, naming configure(), and leaves the mirror
unconfigured. The unconfigured state is reachable only at process start and
through the test-only `_unconfigure()`; the autouse reset configures again
for the next test.
"""
import ast
from pathlib import Path

import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

pytestmark = pytest.mark.skipif(
    _h is None or not hasattr(_h, "combat_k1_next"),
    reason="native combat bindings not built")

from engine.appc import native_combat as nc  # noqa: E402

DT = 1.0 / 60.0
NOT_CONFIGURED = r"configure\(\) has not run"


def _nebula():
    from engine.appc import nebula_runtime
    nebula_runtime._native()


def _radiation():
    from engine.appc import radiation
    radiation._native()


def _subsystem_stage():
    from engine.appc import native_subsystems
    native_subsystems.step_all(DT)


ENTRIES = {
    "k0_weapons": lambda: nc.k0_weapons([], DT),
    "k2_phasers": lambda: nc.k2_phasers([], DT, None),
    "step_scan": lambda: nc.step_scan([]),
    "k4_update": lambda: nc.k4_update(None, []),
    "run_k3": lambda: nc.run_k3(DT, [], None),
    "tractor_force_step": lambda: nc.tractor_force_step([], DT),
    "feed": lambda: nc._feed_ready(),
    "apply_hit": lambda: nc.apply_hit(None, 1.0, None, None),
    "set_condition": lambda: nc.set_condition(None, 1.0),
    "damage_system": lambda: nc.damage_system(None, None, 1.0),
    "set_max_condition": lambda: nc.set_max_condition(None, 1.0),
    "subsystem_stage": _subsystem_stage,
    "nebula_step": _nebula,
    "radiation_step": _radiation,
}


@pytest.mark.parametrize("name", sorted(ENTRIES))
def test_an_entry_before_configure_raises(name):
    """Before configure() the entry raises naming configure(), and the
    mirror stays unconfigured: no entry makes it live, and no damage entry
    hands its call to the caller's Python body."""
    nc._unconfigure()
    with pytest.raises(RuntimeError, match=NOT_CONFIGURED):
        ENTRIES[name]()
    assert not nc._enabled


def test_the_lazy_go_live_is_gone():
    """Fire control has no predicate of its own any more: it is native
    because configure() ran, not because a call made the mirror live."""
    assert not hasattr(nc, "fire_control_native")


def test_after_configure_an_entry_runs():
    """The same entry, configured: it runs (an empty K0 session is one DONE
    record)."""
    nc._unconfigure()
    nc.configure({})
    before = nc.counts()["k0_records"]["DONE"]
    nc.k0_weapons([], DT)
    assert nc.counts()["k0_records"]["DONE"] == before + 1


ENGINE = Path(__file__).resolve().parents[2] / "engine"
# How a module other than native_combat reaches it (`from engine.appc import
# native_combat`, `... as _nc` / `as _native_combat`, `import ... as nc`).
_NC_NAMES = ("native_combat", "_native_combat", "_nc", "nc")
# The pre-configure reads no reader may make: whether the mirror is live
# (an object has a row only once it is pushed: its row decides) and the
# lazy go-live.
_GONE = ("_enabled", "fire_control_native")


def _configured_reads(tree: ast.AST) -> list:
    return [(node.lineno, "%s.%s" % (node.value.id, node.attr))
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in _NC_NAMES and node.attr in _GONE]


def test_no_reader_asks_whether_the_mirror_is_live():
    """No engine module but native_combat reads `_enabled` or calls the lazy
    go-live: a row's presence decides native vs the `_py_*` rule, and a
    native step raises on its own before configure() (_require_live)."""
    found = []
    for path in sorted(ENGINE.rglob("*.py")):
        if path.name == "native_combat.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        found += ["%s:%d: %s" % (path.relative_to(ENGINE.parent), line, what)
                  for line, what in _configured_reads(tree)]
    assert not found, "\n".join(found)


def test_the_scan_sees_a_configured_read():
    """The scan's own falsifier: each form it must catch, caught."""
    src = ("from engine.appc import native_combat as _nc\n"
           "if _nc._enabled: pass\n"
           "native_combat.fire_control_native()\n"
           "if _prof._enabled: pass\n")
    got = _configured_reads(ast.parse(src))
    assert sorted(line for line, _ in got) == [2, 3]
