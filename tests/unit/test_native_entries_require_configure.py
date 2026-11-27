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


def _motion_publish():
    from engine.appc import native_motion
    native_motion.publish_stage()


def _a(cls_name):
    """A bare weapon of `cls_name` (no __init__, so no row and no write):
    the SDK routes check configure() before they look at it."""
    from engine.appc import weapon_subsystems as ws
    cls = getattr(ws, cls_name)
    return cls.__new__(cls)


ENTRIES = {
    "k0_weapons": lambda: nc.k0_weapons([], DT),
    "k2_phasers": lambda: nc.k2_phasers([], DT, None),
    "step_scan": lambda: nc.step_scan(),
    "k4_update": lambda: nc.k4_update(None, []),
    "run_k3": lambda: nc.run_k3(DT, [], None),
    "tractor_force_step": lambda: nc.tractor_force_step([], DT),
    "beam_feed": lambda: nc.beam_feed([], None),
    # The torpedo and VFX feeds (render_feeds.h; T20 slice 20-Xa, 20-I1b
    # review Y M1): configure first, as the beam feed.
    "torpedo_feed": lambda: nc.torpedo_feed(None, {}, None),
    "vfx_feed": lambda: nc.vfx_feed(),
    "apply_hit": lambda: nc.apply_hit(None, 1.0, None, None),
    "set_condition": lambda: nc.set_condition(None, 1.0),
    "damage_system": lambda: nc.damage_system(None, None, 1.0),
    "set_max_condition": lambda: nc.set_max_condition(None, 1.0),
    "subsystem_stage": _subsystem_stage,
    "motion_publish": _motion_publish,
    # The SDK weapon routes (Weapon.Fire, CanFire, FireDumb), C since T20
    # slice 20-Z2 A4 (k1_sdk_routes.h): through the SDK methods.
    "k1_fire": lambda: _a("PhaserBank").Fire(None, None),
    "k1_can_fire": lambda: _a("PhaserBank").CanFire(),
    "k1_dumb_fire": lambda: _a("TorpedoTube").FireDumb(0, 1),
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
    assert not nc._h.combat_live()


def test_the_torpedo_feed_refuses_before_it_prepares_the_table(monkeypatch):
    """Before configure() the torpedo feed raises before the table is made
    current for the frame (render_feeds.cc: `ready` before
    torpedo_table_feed_prepare, which reads projectiles._active): the
    active list is never read (20-I1b review Y M1)."""
    from engine.appc import projectiles
    read = []

    class _Unread(list):
        def __len__(self):
            read.append("len")
            return 0

        def __iter__(self):
            read.append("iter")
            return iter(())
    monkeypatch.setattr(projectiles, "_active", _Unread())
    nc._unconfigure()
    with pytest.raises(RuntimeError, match=NOT_CONFIGURED):
        nc.torpedo_feed(None, {}, None)
    assert read == []


def test_require_live_is_the_flags_c_check(monkeypatch):
    """`_require_live` is THE LIVE FLAG's C check (row_register.h; T20 slice
    20-Z), the one the C entries make in place (review L1): the flag down,
    it raises; up, it passes."""
    from tests.helpers.live_flag import LIVE
    assert nc._require_live is _h.combat_require_live
    nc._require_live()
    monkeypatch.setattr(LIVE, "live", False)
    with pytest.raises(RuntimeError, match=NOT_CONFIGURED):
        nc._require_live()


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


ROOT = Path(__file__).resolve().parents[2]
# Where a reader may live: the engine, the tools and the test helpers
# (review L5). tools/probes holds Python 1.5 sources injected into the
# original stbc.exe, which modern `ast` cannot parse (test_path_indirection
# skips it the same way).
_SCANNED = ("engine", "tools", "tests/helpers")
_UNPARSED = ROOT / "tools" / "probes"
# How a module other than native_combat reaches it (`from engine.appc import
# native_combat`, `... as _nc` / `as _native_combat`, `import ... as nc`).
_NC_NAMES = ("native_combat", "_native_combat", "_nc", "nc")
# The pre-configure reads no reader may make: whether the mirror is live
# (an object has a row only once it is pushed: its row decides) and the
# lazy go-live. `_enabled` is THE LIVE FLAG's C read since T20 slice 20-Z
# (row_register.h), `_h.combat_live()`: _LIVE_READS, any receiver.
_GONE = ("_enabled", "fire_control_native")
_LIVE_READS = ("combat_live",)


def _configured_reads(tree: ast.AST) -> list:
    """`<nc>.<gone>`, `getattr(<nc>, "<gone>"...)` and `from
    ...native_combat import <gone>`. A read inside an `assert` is a
    helper checking its own setup (configure() ran), not a branch, and is
    allowed."""
    asserted = {id(n) for a in ast.walk(tree) if isinstance(a, ast.Assert)
                for n in ast.walk(a)}
    found = []
    for node in ast.walk(tree):
        if id(node) in asserted:
            continue
        if (isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id in _NC_NAMES and node.attr in _GONE):
            found.append((node.lineno,
                          "%s.%s" % (node.value.id, node.attr)))
        elif isinstance(node, ast.Attribute) and node.attr in _LIVE_READS:
            found.append((node.lineno, "." + node.attr))
        elif (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr" and len(node.args) >= 2
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id in _NC_NAMES
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value in _GONE):
            found.append((node.lineno, "getattr(%s, %r)"
                          % (node.args[0].id, node.args[1].value)))
        elif (isinstance(node, ast.ImportFrom)
                and (node.module or "").endswith("native_combat")):
            found += [(node.lineno, "from %s import %s"
                       % (node.module, a.name))
                      for a in node.names if a.name in _GONE]
    return found


def _scanned_files():
    for top in _SCANNED:
        for path in sorted((ROOT / top).rglob("*.py")):
            # (tests/helpers/live_flag.py is THE LIVE FLAG's own test door:
            # it reads and writes the flag, and decides nothing.)
            if path.name == "native_combat.py" \
                    or path == ROOT / "tests/helpers/live_flag.py" \
                    or _UNPARSED in path.parents:
                continue
            yield path


def test_no_reader_asks_whether_the_mirror_is_live():
    """No module but native_combat -- in the engine, the tools or the test
    helpers -- reads `_enabled` or THE LIVE FLAG (`combat_live`), or calls
    the lazy go-live: a row's presence
    decides native vs the `_py_*` rule, and a native step raises on its own
    before configure() (_require_live)."""
    found = []
    for path in _scanned_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        found += ["%s:%d: %s" % (path.relative_to(ROOT), line, what)
                  for line, what in _configured_reads(tree)]
    assert not found, "\n".join(found)


def test_the_scan_reaches_tools_and_helpers():
    """The scan is not vacuous: it parses the tools and the helpers too."""
    files = [p.relative_to(ROOT).as_posix() for p in _scanned_files()]
    for top in _SCANNED:
        assert any(f.startswith(top + "/") for f in files), top
    assert not any(f.startswith("tools/probes/") for f in files)


def test_the_scan_sees_a_configured_read():
    """The scan's own falsifier: each form it must catch, caught."""
    src = ("from engine.appc import native_combat as _nc\n"
           "if _nc._enabled: pass\n"
           "native_combat.fire_control_native()\n"
           "if _prof._enabled: pass\n"
           "if getattr(nc, '_enabled', False): pass\n"
           "from engine.appc.native_combat import _enabled\n"
           "assert nc._enabled, 'a helper checking its own setup'\n"
           "if getattr(_prof, '_enabled'): pass\n"
           "if nc._h.combat_live(): pass\n"
           "assert _h.combat_live()\n")
    got = _configured_reads(ast.parse(src))
    assert sorted(line for line, _ in got) == [2, 3, 5, 6, 9]
