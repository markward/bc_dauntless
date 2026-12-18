"""DAUNTLESS_NATIVE_COMBAT, weapon sleep and the in-engine Python kernel
copies are gone (native App layer Stage 3b, Task 6; spec
docs/superpowers/specs/2026-11-13-native-app-stage3b-weapons-design.md
§3.4, §4.5, §5).

* The switch: K0, K2, K3, K4, native damage, the tick's effect scope and
  the dispatched sensor queries are native always, as fire control already
  was. ``DAUNTLESS_NATIVE_COMBAT=0`` is ignored; ``native_combat`` has no
  ``_switch`` and no ``enabled()``.
* Weapon sleep: ``engine.appc.passive_weapons`` and
  ``engine.appc.passive_state`` (``WakeField``) are deleted, with
  ``DAUNTLESS_PASSIVE_STATE`` / ``DAUNTLESS_PASSIVE_AUDIT``.
* No engine module reads the switch or the passive env vars (an AST scan,
  ruling 2). Native App layer Stage 3c (Task 6) deleted the motion switch
  too: ``DAUNTLESS_NATIVE_MOTION`` is a deleted env string, and
  native_motion has no ``_switch``, ``configure`` or ``enabled``.
* The SDK-surface step methods stay on the weapon classes (SDK-forced: they
  are bound in the SDK's App.py): ``UpdateCharge`` and
  ``TorpedoTube.ReloadTorpedo``. ``TorpedoTube.UpdateReload`` (not in
  App.py) is only the C K0 step's reload (the Python it ports is recorded
  in tests/fixtures/k0_kernel_vectors.json.gz).
"""
import ast
import importlib.util
from pathlib import Path

import pytest

try:
    import _dauntless_host as _h
except ImportError:
    _h = None

from engine.appc import native_combat as nc

ENGINE = Path(__file__).resolve().parents[2] / "engine"
# The env strings no engine module may name any more.
_GONE_ENV = ("DAUNTLESS_NATIVE_COMBAT", "DAUNTLESS_PASSIVE_",
             "DAUNTLESS_NATIVE_MOTION")
# How a module other than native_combat reaches it (`from engine.appc import
# native_combat`, `... as _nc` / `as _native_combat`, `import ... as nc`).
_NC_NAMES = ("native_combat", "_native_combat", "_nc", "nc")


@pytest.mark.skipif(_h is None or not hasattr(_h, "combat_k0_begin"),
                    reason="native combat bindings not built")
def test_switch_env_is_ignored():
    """``DAUNTLESS_NATIVE_COMBAT=0`` then configure(): K0 still runs (its
    session's one DONE record is counted), and the module has no switch to
    read."""
    nc.reset()
    nc.configure({"DAUNTLESS_NATIVE_COMBAT": "0"})
    before = nc.counts()["k0_records"]["DONE"]
    nc.k0_weapons([], 1.0 / 60.0)
    assert nc.counts()["k0_records"]["DONE"] == before + 1
    assert not hasattr(nc, "_switch")
    assert not hasattr(nc, "enabled")
    assert not hasattr(nc, "fire_control_native")


def test_passive_modules_are_gone():
    assert importlib.util.find_spec("engine.appc.passive_weapons") is None
    assert importlib.util.find_spec("engine.appc.passive_state") is None


def _switch_reads(path: Path, tree: ast.AST) -> list:
    """Where `tree` (the module at `path`) reads native_combat's switch or
    names a deleted env var; in native_combat or native_motion, any
    `_switch` / `enabled` (both switches are gone)."""
    own = path.name in ("native_combat.py", "native_motion.py")
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if any(s in node.value for s in _GONE_ENV):
                out.append((node.lineno, "env string %r" % node.value))
        elif isinstance(node, ast.Attribute):
            base = node.value
            if (isinstance(base, ast.Name) and base.id in _NC_NAMES
                    and node.attr in ("_switch", "enabled")):
                out.append((node.lineno, "%s.%s" % (base.id, node.attr)))
        elif own and isinstance(node, ast.Name) and node.id == "_switch":
            out.append((node.lineno, "_switch"))
        elif own and isinstance(node, (ast.FunctionDef, ast.Global)):
            names = ([node.name] if isinstance(node, ast.FunctionDef)
                     else node.names)
            for n in names:
                if n in ("_switch", "enabled"):
                    out.append((node.lineno, "defines %s" % n))
    return out


def test_no_engine_reference_to_the_switch():
    found = []
    for path in sorted(ENGINE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for line, what in _switch_reads(path, tree):
            found.append("%s:%d: %s" % (path.relative_to(ENGINE.parent),
                                        line, what))
    assert not found, "\n".join(found)


def test_the_scan_sees_a_switch_read():
    """The scan's own falsifier: each form it must catch, caught."""
    src = ("from engine.appc import native_combat as _nc\n"
           "if _nc._switch: pass\n"
           "if _nc.enabled(): pass\n"
           "x = {'DAUNTLESS_NATIVE_COMBAT': '0'}\n"
           "y = 'DAUNTLESS_PASSIVE_STATE'\n")
    got = _switch_reads(Path("engine/x.py"), ast.parse(src))
    assert sorted(line for line, _ in got) == [2, 3, 4, 5]
    own = "_switch = False\ndef enabled():\n    return _switch\n"
    got = _switch_reads(Path("engine/appc/native_combat.py"), ast.parse(own))
    assert sorted(line for line, _ in got) == [1, 2, 3]
    got = _switch_reads(Path("engine/appc/native_motion.py"),
                        ast.parse(own))
    assert sorted(line for line, _ in got) == [1, 2, 3]
    got = _switch_reads(Path("engine/x.py"),
                        ast.parse("y = 'DAUNTLESS_NATIVE_MOTION'\n"))
    assert [line for line, _ in got] == [1]


def test_sdk_surface_methods_stay():
    from engine.appc.weapon_subsystems import (
        PhaserBank, PulseWeapon, TorpedoTube,
    )
    assert callable(PhaserBank.UpdateCharge)
    assert callable(PulseWeapon.UpdateCharge)
    assert callable(TorpedoTube.ReloadTorpedo)
    assert not hasattr(TorpedoTube, "UpdateReload")
