"""Presentation code never draws from a gameplay stream (presentation RNG;
map docs/reference/engine/native-combat/rng-map.md §7.5 test 6).

The gameplay stream is the one C game generator (native/src/host/game_rng.h,
C runtime phase 2 Task 4): the SDK's ``App.g_kSystemWrapper.GetRandomNumber``
and the engine's ``_h.rng_*`` draws. Python's process-global ``random`` is
forbidden too (no moved draw uses it, a new one must not). A presentation module, or a
presentation function of a mixed module, draws the presentation generator
(``engine.appc.presentation_rng``) instead, or runs SDK code inside its
``scope()``. Parsed, not grepped: a docstring naming GetRandomNumber is fine,
a call is not.
"""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# Whole modules that only present. The final list (Stage 9+10 Task D6): the
# thin bindings left after Track D (the VFX tables' modules, Task D2) are
# here too, so a Python body grown back into one cannot draw a gameplay
# stream; the bodies that left Python are the native list below.
PRESENTATION_MODULES = (
    "engine/appc/hull_hit_smoke.py",
    "engine/appc/particles.py",
    "engine/appc/hit_vfx.py",
    "engine/appc/shockwaves.py",
    "engine/appc/warp_in_flash.py",
    "engine/appc/explosion_lights.py",
    "engine/appc/camera_shake.py",
    "engine/appc/viewscreen_static.py",
    "engine/rocks/minor_contact.py",
    "engine/appc/crew_speech.py",
    "engine/bridge_idle_gestures.py",
    "engine/bridge_hit_reactions.py",
    "engine/bridge_seated_reactions.py",
    "engine/bridge_extra_gestures.py",
    "engine/compat/fx_api/NanoFX_Lib.py",
    "engine/compat/fx_api/NanoFX_ScriptActions.py",
)

# Functions of a presentation module that write physics, so draw gameplay.
GAMEPLAY_FUNCTIONS = {
    "engine/compat/fx_api/NanoFX_Lib.py": ("CreateRotationSeq",),
    "engine/compat/fx_api/NanoFX_ScriptActions.py": ("SetNanoRotation",),
}

# The presentation functions of modules that also hold gameplay draws.
# (death_cascade's roll_blast_scale is C since C runtime phase 2 Task 12
# slice 3: its stream choice -- S1 for a damaging blast, P for one that only
# shows -- is pinned by test_native_death_throes and test_death_cascade. Its
# final barrage is C since Ruling OVR-1 slice 4d: that it leaves BC's stream
# untouched is pinned by test_native_death_throes
# test_the_final_barrage_draws_only_the_presentation_stream.)
PRESENTATION_FUNCTIONS = {
    "engine/appc/death_cascade.py": ("_debris_explosion", "_death_sound",
                                     "_light", "_tune"),
    "engine/appc/hit_feedback.py": ("_play_audio", "_pick_sound"),
}

# The cascade's own S1 helper (death_cascade._rand) is a gameplay stream too.
_GAMEPLAY_NAMES = {"_rand"}


def _gameplay_draws(tree):
    """(line, what) for every gameplay-stream reference in `tree`."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "GetRandomNumber":
            found.append((node.lineno, "GetRandomNumber"))
        elif isinstance(node, ast.Attribute) and node.attr.startswith("rng_"):
            found.append((node.lineno, node.attr))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "random":
                    found.append((node.lineno, "import random"))
        elif isinstance(node, ast.ImportFrom) and node.module == "random":
            found.append((node.lineno, "from random import"))
        elif isinstance(node, ast.Name) and node.id in _GAMEPLAY_NAMES:
            found.append((node.lineno, node.id))
    return found


def _parse(rel):
    return ast.parse((ROOT / rel).read_text(), filename=rel)


@pytest.mark.parametrize("rel", PRESENTATION_MODULES)
def test_presentation_module_draws_no_gameplay_stream(rel):
    tree = _parse(rel)
    exempt = GAMEPLAY_FUNCTIONS.get(rel, ())
    tree.body = [n for n in tree.body
                 if not (isinstance(n, ast.FunctionDef) and n.name in exempt)]
    assert _gameplay_draws(tree) == [], rel


@pytest.mark.parametrize("rel,name", [
    (rel, name) for rel, names in GAMEPLAY_FUNCTIONS.items()
    for name in names])
def test_physics_writer_draws_the_gameplay_stream(rel, name):
    funcs = [n for n in ast.walk(_parse(rel))
             if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(funcs) == 1, (rel, name)
    assert [w for _l, w in _gameplay_draws(funcs[0])] == ["GetRandomNumber"]


@pytest.mark.parametrize("rel,name", [
    (rel, name) for rel, names in PRESENTATION_FUNCTIONS.items()
    for name in names])
def test_presentation_function_draws_no_gameplay_stream(rel, name):
    funcs = [n for n in ast.walk(_parse(rel))
             if isinstance(n, ast.FunctionDef) and n.name == name]
    assert len(funcs) == 1, (rel, name)
    assert _gameplay_draws(funcs[0]) == [], (rel, name)


def test_the_guard_sees_a_gameplay_draw():
    """The guard itself: each form it forbids is found."""
    src = ("import random\n"
           "from random import choice\n"
           "def f():\n"
           "    App.g_kSystemWrapper.GetRandomNumber(3)\n"
           "    _h.rng_uniform(0, 1)\n"
           "    return _rand(4)\n")
    assert sorted(w for _l, w in _gameplay_draws(ast.parse(src))) == sorted([
        "import random", "from random import", "GetRandomNumber",
        "rng_uniform", "_rand"])


# ── The native presentation bodies (Stage 9+10 Tasks D2, D3, D5, E1) ──────
#
# The presentation code that left Python in Track D and E: HIT_PRESENT's
# delivery and the hull-wear table (native/src/host/hit_present.cc), the
# particle records' seed (particle_records.cc), K2's resting contacts
# (k2_present.cc) and the VFX tables and feeds (vfx_tables.cc,
# vfx_bindings.cc). They must never reach a gameplay stream: the game
# generator (game_rng.h: `rng::`, `game_stream`, `get_random_number`), the
# SDK's GetRandomNumber by name, or Python's `random` module (imported by
# name). The first two draw P natively (presentation_rng.h
# presrng::draw_*); the other three draw nothing at all. C++ is not parsed:
# its comments are stripped and the code text read.

#: Native presentation sources -> whether they draw P (the premise checked).
NATIVE_PRESENTATION_BODIES = {
    "native/src/host/hit_present.cc": True,
    "native/src/host/particle_records.cc": True,
    "native/src/host/k2_present.cc": False,
    "native/src/host/vfx_tables.cc": False,
    "native/src/host/vfx_bindings.cc": False,
}


def _cxx_code(rel):
    """`rel`'s C++ text with comments blanked (string literals kept)."""
    import re
    text = (ROOT / rel).read_text()
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"//[^\n]*", " ", text)


def _native_gameplay_draws(code):
    import re
    found = []
    if "GetRandomNumber" in code:
        found.append("GetRandomNumber")
    if re.search(r'"random"', code):
        found.append('"random" (the S2 module)')
    for m in re.finditer(r"\b(rng::|game_stream|get_random_number)", code):
        found.append(m.group(1))
    for m in re.finditer(r"\b(std::rand|rand_r|std::mt19937|random_device)\b",
                         code):
        found.append(m.group(1))
    return found


@pytest.mark.parametrize("rel", sorted(NATIVE_PRESENTATION_BODIES))
def test_native_presentation_body_draws_only_p(rel):
    code = _cxx_code(rel)
    assert _native_gameplay_draws(code) == [], rel
    draws_p = NATIVE_PRESENTATION_BODIES[rel]
    assert ("presrng::draw_" in code) == draws_p, (
        "premise: %s %s P natively" % (rel, "draws" if draws_p else
                                       "draws no"))


def test_the_native_guard_sees_a_gameplay_draw():
    code = ('PyObject_CallMethod(w, "GetRandomNumber", "i", 3);\n'
            'PyImport_ImportModule("random");\n'
            'auto k = dauntless::rng::game_stream().randbelow(4);\n'
            'int x = std::rand();\n')
    assert _native_gameplay_draws(code) == [
        "GetRandomNumber", '"random" (the S2 module)', "rng::",
        "game_stream", "std::rand"]
