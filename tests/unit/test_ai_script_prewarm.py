"""Boot prewarm of the stock combat AI scripts (Stage 6a, Task 1).

BuilderAI activation imports FedAttack, the PlainAI scripts and the
Conditions on first use, and the SDK loader lifts + transforms + compiles
each module on its first import in a process (SIG-243: 118 ms and 59 ms
spikes mid-battle). `host_loop._PREWARM_SDK_MODULES` imports them at boot.

The exclusion rule: a module whose import allocates an event type (directly
or through a module-level import) is NOT prewarmed. This is no longer needed
for safety: the event-type counter counts up for the whole process and a
mission start never resets it (tests/conftest.py's per-test reset is
test-only). The exclusion stays until a separate follow-up lifts it.

These tests evict the AI.* / Conditions.* modules from sys.modules and
restore them, and the event-type counter, afterwards (the process is shared).
"""
import importlib
import sys
import types

import pytest

import App

_PREFIXES = ("AI.", "Conditions.")

# Modules the prewarm deliberately leaves out: each allocates an event type
# at import (Warp.py, ConditionPulseReady.py) or imports Warp at module
# level (the two FollowThroughWarp scripts, WarpBeforeDeath).
EXCLUDED = frozenset({
    "AI.PlainAI.Warp",
    "Conditions.ConditionPulseReady",
    "AI.PlainAI.FollowThroughWarp",
    "AI.Compound.FollowThroughWarp",
    "AI.Compound.Parts.WarpBeforeDeath",
})


@pytest.fixture
def clean_ai_modules():
    """Evict every AI.* / Conditions.* module; restore them and the event
    counter on exit."""
    saved = {n: m for n, m in sys.modules.items() if n.startswith(_PREFIXES)}
    parents = {}
    for name in saved:
        parent, _, leaf = name.rpartition(".")
        pm = sys.modules.get(parent)
        if pm is not None and hasattr(pm, leaf):
            parents[(parent, leaf)] = getattr(pm, leaf)
    counter = App._next_event_type_id
    # Building trees from the re-imported modules makes ai_optimized cache a
    # non-lethal subclass per NEW SDK class and publish it as a module global
    # (FireScript_NonLethal, for pickle). Restore both, or the global keeps
    # naming a subclass of the evicted module's class while the restored
    # module's class maps to the old one (gate 2026-11-17: class identity and
    # pickle failures in later tests).
    from engine.appc import ai_optimized
    nl_cache = dict(ai_optimized._NON_LETHAL_CLASSES)
    nl_globals = {k: v for k, v in vars(ai_optimized).items()
                  if k.endswith("_NonLethal")}
    for name in saved:
        del sys.modules[name]
    try:
        yield
    finally:
        for name in [n for n in sys.modules if n.startswith(_PREFIXES)]:
            del sys.modules[name]
        sys.modules.update(saved)
        for (parent, leaf), obj in parents.items():
            setattr(sys.modules[parent], leaf, obj)
        App._next_event_type_id = counter
        ai_optimized._NON_LETHAL_CLASSES.clear()
        ai_optimized._NON_LETHAL_CLASSES.update(nl_cache)
        for k in [k for k in vars(ai_optimized) if k.endswith("_NonLethal")]:
            if k not in nl_globals:
                delattr(ai_optimized, k)
        for k, v in nl_globals.items():
            setattr(ai_optimized, k, v)


def test_prewarm_does_not_allocate_event_types(clean_ai_modules):
    from engine import host_loop
    before = App._next_event_type_id
    host_loop._prewarm_sdk_modules()
    assert App._next_event_type_id == before
    assert "AI.Compound.FedAttack" in sys.modules   # it did prewarm


def test_prewarm_names_are_stock_modules():
    from engine import host_loop, stock_scripts
    for name in host_loop._PREWARM_SDK_MODULES:
        assert stock_scripts.find(name.replace(".", "/")) is not None, name
        assert name not in EXCLUDED


def _sdk_loaded():
    from engine import stock_scripts
    return {n for n in sys.modules
            if n.startswith(_PREFIXES) and stock_scripts.is_stock(
                n.replace(".", "/"))}


# (compound, keywords, species, ship has a cloaking device). BasicAttack
# picks Fed / NonFed / the cloak wrapper from the last two; QuickBattle
# passes UseCloaking=1.
CASES = (
    ("BasicAttack", {}, App.SPECIES_FEDERATION_START, False),
    ("BasicAttack", {}, App.SPECIES_CARDASSIAN_START, False),
    ("BasicAttack", {"UseCloaking": 1}, App.SPECIES_CARDASSIAN_START, True),
    ("FedAttack", {}, App.SPECIES_FEDERATION_START, False),
    ("NonFedAttack", {}, App.SPECIES_CARDASSIAN_START, False),
    ("CloakAttackWrapper", {}, App.SPECIES_CARDASSIAN_START, True),
    ("CloakAttack", {}, App.SPECIES_CARDASSIAN_START, True),
    ("StarbaseAttack", {}, App.SPECIES_FEDERATION_START, False),
)


def test_prewarm_covers_stock_combat_compounds(clean_ai_modules):
    from engine import host_loop
    from engine.appc import ai_driver
    from engine.core.game import (
        Game, Episode, Mission, Game_GetCurrentGame, _set_current_game)
    from engine.appc.subsystems import CloakingSubsystem
    from tests.helpers import sdk_ai_world

    host_loop._prewarm_sdk_modules()
    warmed = _sdk_loaded()

    mission = Mission()
    mission.SetScript("tests.unit.test_ai_script_prewarm")
    episode = Episode()
    episode.SetCurrentMission(mission)
    game = Game()
    game.SetCurrentEpisode(episode)
    prev_game = Game_GetCurrentGame()
    prev_sets = dict(App.g_kSetManager._sets)
    _set_current_game(game)
    sdk_ai_world.retire_previous_side()
    try:
        for module, kwargs, species, cloak in CASES:
            ships, target = sdk_ai_world.world()
            ship = ships[0]
            ship.GetShipProperty = (
                lambda sp=species: types.SimpleNamespace(GetSpecies=lambda: sp))
            if cloak:
                ship.SetCloakingSubsystem(CloakingSubsystem("Cloak"))
            mod = importlib.import_module("AI.Compound." + module)
            tree = mod.CreateAI(ship, "Target", **kwargs)
            ai_driver._activate_builder(tree)
            sdk_ai_world.retire_previous_side()
    finally:
        sdk_ai_world.retire_previous_side()
        _set_current_game(prev_game)
        App.g_kSetManager._sets.clear()
        App.g_kSetManager._sets.update(prev_sets)
    late = _sdk_loaded() - warmed
    assert late <= EXCLUDED, sorted(late - EXCLUDED)


def test_prewarm_skips_a_name_a_mod_overrides(clean_ai_modules, tmp_path):
    """A mod's own AI.PlainAI.Stay allocates an event type at module level:
    the boot prewarm must not import it (the exclusion rule only knows the
    stock files); every other listed name still prewarms."""
    from engine import host_loop, mods
    mod = tmp_path / "M" / "Scripts" / "AI" / "PlainAI" / "Stay.py"
    mod.parent.mkdir(parents=True)
    mod.write_text("import App\nET_X = App.UtopiaModule_GetNextEventType()\n")
    mods.configure(mods.build_index(tmp_path))
    try:
        before = App._next_event_type_id
        host_loop._prewarm_sdk_modules()
        assert App._next_event_type_id == before
        assert "AI.PlainAI.Stay" not in sys.modules
        assert "AI.Compound.FedAttack" in sys.modules
    finally:
        mods.configure(None)
