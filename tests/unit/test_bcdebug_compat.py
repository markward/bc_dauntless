"""`bcdebug`: Kobayashi Maru's debug-log module, served by Dauntless.

KM's tooling put `from bcdebug import debug` at the top of its scripts, and
mods built on KM-processed files inherited the line (the Enterprise F's
Foundation plugin imports it and never calls it). KM's own copy starts with
`import nt` (Windows only), so a mod without KM -- or with KM's copy -- failed
to load. Dauntless claims the name: ours always wins.

Ours keeps the useful half of what KM logged: the function-entry markers KM's
tooling inserted (`debug(__name__ + ", EvalFunc")`) are dropped, and a real
message (`debug("MISSING SHIP: %s" % pcScript)`) is shown once on stderr.
"""
import importlib
import sys

import pytest

from engine import foundation, mods
from engine.foundation import loader, quickbattle


@pytest.fixture
def bcdebug():
    """A fresh module per test, so its shown-once memory starts empty."""
    sys.modules.pop("bcdebug", None)
    module = importlib.import_module("bcdebug")
    yield module
    sys.modules.pop("bcdebug", None)


@pytest.fixture
def clean_mods():
    foundation.reset()
    quickbattle.reset()
    mods.configure(None)
    sys.modules.pop("bcdebug", None)
    yield
    foundation.reset()
    quickbattle.reset()
    mods.configure(None)
    sys.modules.pop("bcdebug", None)


def _touch(p, body):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)


def test_bcdebug_is_served_by_dauntless(bcdebug):
    assert bcdebug.__file__.replace("\\", "/").endswith("engine/compat/bcdebug.py")


def test_km_surface_is_present(bcdebug):
    """What KM scripts can reach: `debug`, `debug_save` and the `DEBUG`
    switch, which KM shipped as 0."""
    assert callable(bcdebug.debug)
    assert callable(bcdebug.debug_save)
    assert bcdebug.DEBUG == 0


def test_a_plugin_importing_bcdebug_loads(tmp_path, clean_mods):
    """The Enterprise F case: line 1 is the import; nothing calls it."""
    ran = tmp_path / "ran.txt"
    _touch(tmp_path / "M" / "scripts" / "Custom" / "Ships" / "ship.py",
           "from bcdebug import debug\n"
           "open(%r, 'a').write('ran\\n')\n" % str(ran))

    mods.configure(mods.build_index(tmp_path))
    report = loader.load_plugins()

    assert report.failures == []
    assert ran.read_text(encoding="utf-8").strip() == "ran"


def test_a_mod_shipping_kms_copy_still_gets_ours(tmp_path, clean_mods):
    """KM's bcdebug.py imports `nt`; a mod bundling it must not break."""
    ran = tmp_path / "ran.txt"
    scripts = tmp_path / "M" / "scripts"
    _touch(scripts / "bcdebug.py", "import nt\nDEBUG=0\ndef debug(s):\n\tpass\n")
    _touch(scripts / "Custom" / "Ships" / "ship.py",
           "from bcdebug import debug\n"
           "debug(__name__ + ', Setup')\n"
           "open(%r, 'a').write('ran\\n')\n" % str(ran))

    mods.configure(mods.build_index(tmp_path))
    report = loader.load_plugins()

    assert report.failures == []
    assert ran.read_text(encoding="utf-8").strip() == "ran"
    assert sys.modules["bcdebug"].__file__.replace("\\", "/").endswith(
        "engine/compat/bcdebug.py")


@pytest.mark.parametrize("marker", [
    "AI.Compound.BasicAttack, EvalFunc",
    "__foundation__.EnterpriseF, __init__",
    "CameraModes.py, DropAndWatch",
    "Maelstrom.Episode4.E4M6.E4M6, DebugPrint",
])
def test_function_entry_markers_are_dropped(bcdebug, capsys, marker):
    bcdebug.debug(marker)
    bcdebug.debug_save(marker)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("message", [
    "MISSING SHIP: ships.Century",
    "Finished configuring Saffi",
    "******* Commanding officer not found *********",
    "Tried to dock with a starbase with no docking point: Starbase 12",
    "Loading AI.Foo AI module...",
    "x, y and z",
])
def test_real_messages_are_shown(bcdebug, capsys, message):
    bcdebug.debug(message)
    assert capsys.readouterr().err == "[bcdebug] %s\n" % message


def test_a_message_is_shown_once(bcdebug, capsys):
    for _ in range(3):
        bcdebug.debug("MISSING SHIP: ships.Century")
    bcdebug.debug_save("MISSING SHIP: ships.Century")
    assert capsys.readouterr().err.count("MISSING SHIP") == 1


def test_debug_save_shows_messages_too(bcdebug, capsys):
    bcdebug.debug_save("Unexpected NULL Ptr")
    assert capsys.readouterr().err == "[bcdebug] Unexpected NULL Ptr\n"


def test_empty_and_non_string_arguments_never_raise(bcdebug, capsys):
    class Unprintable:
        def __str__(self):
            raise ValueError("no")

    bcdebug.debug("")
    bcdebug.debug(None)
    bcdebug.debug(42)
    bcdebug.debug(Unprintable())
    assert capsys.readouterr().err == "[bcdebug] None\n[bcdebug] 42\n"


def test_distinct_messages_are_capped(bcdebug, capsys):
    """A script looping over distinct messages cannot flood the log."""
    cap = bcdebug._MAX_SHOWN
    for i in range(cap + 5):
        bcdebug.debug("message %d" % i)
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == cap + 1
    assert lines[-1].startswith("[bcdebug] further messages not shown")
