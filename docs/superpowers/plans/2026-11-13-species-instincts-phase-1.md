# Species Instincts — Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every Quick Battle wing fights with its commander's species temperament: the wing's decision scores and dials shift per temperament, switched by a "Species instincts" row in the setup screen.

**Architecture:** A ship's species is resolved once by a new `ship_catalog.species_of(ship)`. A new `engine/instincts/` package holds two JSON tables (species → temperament, temperament → score multipliers + wing dial overrides) and the per-battle switch. The wing brain stores the commander's temperament on the `Wing`, multiplies decision scores by it in `decisions.pick`, and runs each wing tick inside a `dials.overlay(...)` so every existing `dials.get` call reads the temperament's values with no call-site changes.

**Tech Stack:** Python 3.11, pytest, CEF page JS (`native/assets/ui-cef/js/quick_battle_setup.js`).

**Spec:** `docs/superpowers/specs/2026-11-13-species-instincts-design.md` (Phase 1 = §8's step 1: species resolution + data + switch + the weight-only parts of every temperament). Later phases (ship-level layer §4/§6.4/§6.5, Cardassian packs §5.2, dormancy §5.1, Romulan ambush §5.3, Federation volley §5.4, objective §5.5, escape §5.6, mod data files §6.2) are separate plans written after Mark plays Phase 1.

## Global Constraints

- Quick Battle only; campaign untouched; the player never driven (spec §2, §7).
- Instincts Off must reproduce today's wings exactly; Default temperament = empty multipliers and no dial overrides, so an all-Default battle with instincts On is identical to Off (spec §4, §7).
- `DAUNTLESS_INSTINCTS=0` forces off; `DAUNTLESS_INSTINCTS_LOG=1` logs (spec §6.6).
- Setup row label **"Species instincts"**, On by default, saved in presets; an older preset with no key reads On (spec §6.6).
- Data files: unknown keys REJECTED at load (spec §6.2).
- Species resolution order: catalog `species` → Foundation `race.name` → stock number band → `"Default"` (spec §6.1).
- Never write a path containing `game`/`sdk` segments; never capture a path at import (CLAUDE.md).
- Focused test files only. Never run whole suites or either gate. Never run destructive git (`git checkout --`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`/`add .`); stage explicit paths. Work on a branch, not `main` (`git checkout -b feat/species-instincts-p1`).

## Review Focus

1. **Overlay leaks past the tick.** An exception inside `tick_wing` must not leave a temperament's dials applied to the next wing or to code outside the brain. Expected: the overlay is cleared in a `finally`. Test in Task 3 (`test_overlay_cleared_on_exception`).
2. **A score multiplier of 0 and stickiness.** A current decision whose multiplied score is 0 must not win on the stickiness bonus (existing `_best` rule keys on `s > 0`). Expected: a Klingon wing in a running withdraw leaves it next tick. Test in Task 4 (`test_zero_multiplier_drops_a_current_decision`).
3. **Commander with no resolvable species / a modded ship whose script leaf matches nothing.** Expected: `"Default"`, never an exception that stops the wing. Test in Task 1 (`test_unresolvable_ship_is_default`) and Task 5 (`test_wing_with_unknown_commander_is_default`).
4. **Overrides that break a dial invariant** (`rotate_in_shield >= rotate_out_shield`, `_MIN`/`_MAX` ranges). Expected: load fails naming the temperament and dial. Test in Task 2 (`test_override_outside_range_rejected`, `test_rotate_order_enforced`).
5. **Preset round-trip.** An old preset without `"instincts"` loads On; a saved Off reloads Off. Test in Task 6 (`test_older_preset_has_instincts_on`, `test_instincts_round_trip`).

---

### Task 1: `species_of(ship)` — one answer to "what species is this ship"

**Files:**
- Create: `engine/ship_catalog/species_of.py`
- Modify: `engine/ship_catalog/tables.py` (add `species_for_number`), `engine/ship_catalog/catalog.py:392` (`RACE_TO_SPECIES` gains `"dom": "Dominion"`, `"breen": "Breen"`, `"borg": "Borg"`), `engine/ship_catalog/__init__.py` (export `species_of`, `species_for_number`), `engine/compat/fx_api/NanoFX_Lib.py:92-123` (`_leaf`, `_shipdef_for` move out; `GetSpeciesName` keeps its contract by calling the shared helpers)
- Test: `tests/unit/test_ship_catalog_species_of.py`

**Interfaces:**
- Produces: `species_of(ship) -> str` (never raises; `"Default"` when nothing resolves); `species_for_number(n: int) -> str | None`; `script_leaf(ship) -> str`; `shipdef_for(leaf: str)` (moved from NanoFX, same behaviour).

- [ ] **Step 1: Write the failing tests**

```python
class _Prop:
    def __init__(self, n): self.n = n
    def GetSpecies(self): return self.n

class _Ship:
    def __init__(self, script="ships.Galaxy", number=0):
        self.script, self.number = script, number
    def GetScript(self): return self.script
    def GetShipProperty(self): return _Prop(self.number)

def test_catalog_species_wins(monkeypatch): ...
    # catalog.entry("Galaxy") -> entry with species "Federation"; number 401
    # assert species_of(_Ship("ships.Galaxy", 401)) == "Federation"
def test_race_used_when_catalog_has_none(monkeypatch): ...
    # entry -> None; shipdef_for -> obj with race=RACES["Dominion"]
    # assert species_of(...) == "Dominion"
def test_number_band_last(monkeypatch): ...
    # entry None, shipdef None: 103 -> "Federation", 215 -> "Cardassian",
    # 301 -> "Romulan", 401 -> "Klingon", 505 -> "Kessok", 601 -> "Ferengi",
    # 715 -> "Borg", 0 -> "Default", 750 -> "Default"
def test_unresolvable_ship_is_default():
    class Broken:
        def GetScript(self): raise RuntimeError
        def GetShipProperty(self): return None
    assert species_of(Broken()) == "Default"
def test_race_to_species_knows_mod_races():
    assert RACE_TO_SPECIES["dom"] == "Dominion"
    assert RACE_TO_SPECIES["breen"] == "Breen"
    assert RACE_TO_SPECIES["borg"] == "Borg"
def test_nanofx_species_name_unchanged(monkeypatch): ...
    # NanoFX_Lib.GetSpeciesName returns the catalog/race/"Default" answers as
    # before (it does NOT use the number band: its callers predate it)
```

Monkeypatch `engine.ship_catalog.species_of.catalog_entry` and `.shipdef_for` (module-level seams) rather than building a fake install.

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_ship_catalog_species_of.py -v` — Expected: FAIL (module missing).

- [ ] **Step 3: Implement** `species_of`, `species_for_number`, `script_leaf`, `shipdef_for` in `engine/ship_catalog/species_of.py`. Bands: 100-199 Federation, 200-299 Cardassian, 300-399 Romulan, 400-499 Klingon, 500-599 Kessok, 600-699 Ferengi, exactly 715 Borg, else None. Every App call in a try; any exception → next source.

- [ ] **Step 4: Run** the new test file plus `tests/unit/test_ship_catalog_species.py tests/unit/test_species_to_torp_fallback.py` — Expected: PASS.

- [ ] **Step 5: Commit** `git add` the five files + test; `git commit -m "feat(instincts): species_of resolves a ship's species"`.

---

### Task 2: Temperament tables, loader and switch

**Files:**
- Create: `engine/instincts/__init__.py`, `engine/instincts/temperaments.py`, `engine/instincts/temperaments.json`, `engine/instincts/species_map.json`, `engine/instincts/switch.py`
- Test: `tests/unit/test_instincts_temperaments.py`

**Interfaces:**
- Consumes: `engine.wings.dials.DEFAULTS`, `_MIN`, `_MAX`; `engine.wings.decisions.registered()` (decision names).
- Produces:
  - `@dataclass(frozen=True) Temperament(name: str, score_mult: Mapping[str, float], dials: Mapping[str, float])`
  - `temperaments.get(name: str) -> Temperament` (unknown name → Default)
  - `temperaments.names() -> tuple[str, ...]` (the nine, Default first)
  - `temperaments.for_species(species: str) -> str` (case-folded lookup; unmapped → `"Default"`)
  - `temperaments.reload() -> None` (re-read both files; tests and the dial group)
  - `temperaments.set_override(name: str, key: str, value: float) -> None` (live dev tuning, not persisted; key is a dial name or `"x:<decision>"`)
  - `switch.enabled() -> bool` (`DAUNTLESS_INSTINCTS != "0"` AND the battle flag)
  - `switch.set_battle(on: bool) -> None`, `switch.reset() -> None` (battle flag back to False)
  - `switch.log(msg: str) -> None` (prints `[instincts] <msg>` to stderr only under `DAUNTLESS_INSTINCTS_LOG=1`)

**File formats.** `species_map.json`: `{"<Species>": "<Temperament>", ...}` with the spec §6.2 table verbatim (Klingon, Gorn, Hirogen, Nausicaan, Kazon → Klingon; Romulan, Reman, Son'a, Suliban, Orion → Romulan; Cardassian → Cardassian; Dominion, Jem'Hadar, Vorta, Breen → Dominion; Borg, Species 8472, Tholian → Borg; Kessok → Kessok; Federation, Vulcan, Andorian, Tellarite, Bajoran, Maquis → Federation; Ferengi → Ferengi; Civilian, Neutral → Default). `temperaments.json`: `{"<Name>": {"score_mult": {...}, "dials": {...}}, ...}`; both inner keys optional; no other key allowed.

**Starting values** (Claude's tuning start for Mark's live pass; the bar is spec §1 "significant"):

| Temperament | score_mult | dials |
|---|---|---|
| Default | — | — |
| Klingon | swarm_weakest 2.0, withdraw 0.0, protect 0.5 | ram_chance 0.85, desperate_hull 0.25, rotate_out_shield 0.05, rotate_out_hull 0.15, guard_count 0 |
| Romulan | protect 2.0, flank 1.6, feint 1.6, swarm_commander 1.3 | guard_count 2, heavy_fire_frac 0.08, heavy_fire_attackers 2, protect_member_frac 0.8, ram_chance 0.05 |
| Cardassian | regroup 1.5 | leash_gu 120, leash_slack_gu 50, regroup_gather_gu 60 |
| Kessok | disable 2.0, swarm_weakest 0.7 | disable_threat 1.0, ram_chance 0.0 |
| Ferengi | swarm_weakest 2.0, swarm_commander 0.3, withdraw 1.5 | withdraw_odds 0.9, withdraw_wing_frac 0.85, odds_ratio 1.2, desperate_hull 0.7, ram_chance 0.0 |
| Dominion | withdraw 0.0, protect 0.3 | rotate_out_shield 0.0, rotate_out_hull 0.0, rotate_cap_frac 0.0, ram_chance 0.9, desperate_hull 0.3 |
| Borg | withdraw 0.0 | rotate_cap_frac 0.0, ram_chance 0.0, desperate_hull 0.0 |
| Federation | focus_face 1.8, envelop 1.8, disable 1.4, reinforce 1.6 | secondary_share 0.0, ram_chance 0.0, desperate_hull 0.3 |

- [ ] **Step 1: Write the failing tests**

```python
def test_nine_temperaments_default_first():
    assert temperaments.names() == ("Default", "Federation", "Klingon", "Romulan",
        "Cardassian", "Kessok", "Ferengi", "Dominion", "Borg")
def test_default_is_empty():
    t = temperaments.get("Default")
    assert dict(t.score_mult) == {} and dict(t.dials) == {}
def test_species_map_case_folded_and_long_tail():
    assert temperaments.for_species("klingon") == "Klingon"
    assert temperaments.for_species("Reman") == "Romulan"
    assert temperaments.for_species("Jem'Hadar") == "Dominion"
    assert temperaments.for_species("Species 8472") == "Borg"
    assert temperaments.for_species("Civilian") == "Default"
    assert temperaments.for_species("Pakled") == "Default"
def test_unknown_top_level_key_rejected(tmp_path, monkeypatch): ...
    # {"Klingon": {"score_mult": {}, "mood": 1}} -> ValueError naming "mood"
def test_unknown_decision_rejected(...): ...   # score_mult {"charge": 1.0}
def test_unknown_dial_rejected(...): ...       # dials {"bravery": 1.0}
def test_override_outside_range_rejected(...): ...  # ram_chance 1.5 -> ValueError "Klingon" "ram_chance"
def test_rotate_order_enforced(...): ...       # rotate_out_shield 0.9 > default rotate_in_shield 0.6
def test_species_map_unknown_temperament_rejected(...): ...  # "Gorn": "Lizard"
def test_switch_env_and_battle(monkeypatch):
    switch.reset(); assert not switch.enabled()
    switch.set_battle(True); assert switch.enabled()
    monkeypatch.setenv("DAUNTLESS_INSTINCTS", "0"); assert not switch.enabled()
def test_set_override_live():
    temperaments.set_override("Klingon", "x:protect", 0.2)
    assert temperaments.get("Klingon").score_mult["protect"] == 0.2
    temperaments.reload()
    assert temperaments.get("Klingon").score_mult["protect"] == 0.5
```

The loader reads the two files through a module-level seam (`_read(name) -> dict`) the rejection tests monkeypatch. File location: `Path(__file__).with_name(...)`, resolved inside `_read`, never at import.

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_instincts_temperaments.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** the package and both JSON files with the values above. Load lazily on first `get`/`for_species`.
- [ ] **Step 4: Run** the test file — Expected: PASS.
- [ ] **Step 5: Commit** `feat(instincts): temperament tables, loader and switch`.

---

### Task 3: Dial overlay

**Files:**
- Modify: `engine/wings/dials.py` (`get`, new `overlay`)
- Test: `tests/unit/test_wings_dials.py` (append)

**Interfaces:**
- Produces: `dials.overlay(overrides: Mapping[str, float])` — a context manager; inside it `get(name)` returns `overrides[name]` when present, else the live table. Nesting replaces (innermost wins wholesale); exit restores the previous overlay in a `finally`. `current()` and `step()` are unchanged (they show/tune the base table).

- [ ] **Step 1: Write the failing tests**

```python
def test_overlay_wins_inside_only():
    dials.reset()
    with dials.overlay({"ram_chance": 0.9}):
        assert dials.get("ram_chance") == 0.9
        assert dials.get("leash_gu") == 200.0
    assert dials.get("ram_chance") == 0.3
def test_overlay_cleared_on_exception():
    with pytest.raises(RuntimeError):
        with dials.overlay({"ram_chance": 0.9}):
            raise RuntimeError
    assert dials.get("ram_chance") == 0.3
def test_empty_overlay_is_identity():
    with dials.overlay({}):
        assert all(dials.get(k) == float(v) for k, v in dials.DEFAULTS.items())
def test_current_ignores_overlay():
    with dials.overlay({"ram_chance": 0.9}):
        assert dials.current()["ram_chance"] == 0.3
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_wings_dials.py -v` — Expected: new tests FAIL.
- [ ] **Step 3: Implement** with a module-level `_overlay: Mapping | None`.
- [ ] **Step 4: Run** `tests/unit/test_wings_dials.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(wings): dial overlay for per-wing temperaments`.

---

### Task 4: Score multipliers in `pick`

**Files:**
- Modify: `engine/wings/decisions.py:12-71` (`Context` gains `score_mult: Mapping[str, float] = field(default_factory=dict)`), `engine/wings/decisions.py:782-804` (`pick`)
- Test: `tests/unit/test_wings_decisions_instincts.py`

**Interfaces:**
- Produces: `Context.score_mult`. `pick` multiplies every decision's score by `ctx.score_mult.get(d.name, 1.0)` once, BEFORE both the baseline and the challenger comparisons; all later logic sees only the multiplied scores. Decision `score()` methods are unchanged.

- [ ] **Step 1: Write the failing tests** (reuse `V`/`_ctx` from `tests/unit/test_wings_decisions.py` by copying the two helpers)

```python
def test_empty_mult_is_todays_pick():   # same contexts as test_swarm_weakest_when_not_outmatched
    ctx = _ctx([V("a"), V("b", 10)], [V("x", 50)])
    assert decisions.pick(ctx).name == "swarm_weakest"
def test_mult_can_flip_the_winner():
    ctx = _ctx([V("a"), V("b", 10)], [V("x", 50)])
    ctx.score_mult = {"swarm_weakest": 0.2}
    assert decisions.pick(ctx).name == "swarm_commander"
def test_zero_multiplier_drops_a_current_decision():
    # a context where Withdraw scores 2.5 (outmatched, below withdraw_wing_frac;
    # build it as test_wings_decisions_b.py's withdraw test does), current="withdraw"
    ctx.score_mult = {"withdraw": 0.0}
    assert decisions.pick(ctx).name != "withdraw"
def test_baseline_challenge_uses_multiplied_scores():
    # current="swarm_weakest" (1.0); a challenger at raw 1.2 (focus_face context
    # from test_wings_decisions_c.py) with score_mult {"focus_face": 0.5} -> 0.6
    # does NOT win; with {"focus_face": 1.0} it does
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_wings_decisions_instincts.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new file plus `tests/unit/test_wings_decisions.py tests/unit/test_wings_decisions_b.py tests/unit/test_wings_decisions_c.py tests/unit/test_wings_decisions_d.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(wings): temperament score multipliers in pick`.

---

### Task 5: A wing fights with its commander's temperament

**Files:**
- Create: `engine/instincts/wing.py`
- Modify: `engine/wings/roster.py:46` (`Wing.temperament: str = "Default"`), `engine/wings/brain.py:103-120` (`arm_chain`), `engine/wings/brain.py:315-319` (handover), `engine/wings/brain.py:356-386` (Context gets `score_mult`), `engine/wings/brain.py:1154-1163` (`tick_safely` wraps `tick_wing` in the overlay), `engine/quickbattle/wings_qb.py:124-130` (`switch.set_battle(plan.instincts)` before the early return), `engine/quickbattle/wings_qb.py:303` (`reset` calls `switch.reset()`)
- Test: `tests/unit/test_instincts_wing.py`, `tests/host/test_qb_wings.py` (append)

**Interfaces:**
- Consumes: `species_of` (Task 1), `temperaments.for_species/get` (Task 2), `switch.enabled/log` (Task 2), `dials.overlay` (Task 3), `Context.score_mult` (Task 4), `plan.instincts` (Task 6 adds the field; in this task read it with `getattr(plan, "instincts", True)` and Task 6 replaces it with the attribute).
- Produces: `instincts.wing.temperament_of(ship) -> str` (`"Default"` when the switch is off, the ship is None, or anything raises); `instincts.wing.refresh(wing, ship) -> None` (sets `wing.temperament`, logs `"<wing_id> temperament <T> (commander <name>, species <S>)"` on a change).

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_instincts_wing.py`:
```python
def test_off_is_default(monkeypatch):     # switch.reset(); a Klingon ship -> "Default"
def test_on_reads_commander_species(monkeypatch):  # set_battle(True); species_of -> "Gorn" -> "Klingon"
def test_wing_with_unknown_commander_is_default(monkeypatch):  # species_of raises -> "Default"
def test_refresh_sets_and_logs_once(monkeypatch, capsys):  # DAUNTLESS_INSTINCTS_LOG=1; two refreshes, one line
def test_tick_safely_applies_overlay(monkeypatch):
    # roster wing with temperament "Klingon"; monkeypatch brain.tick_wing to
    # record dials.get("ram_chance") -> 0.85 inside; after tick_safely,
    # dials.get("ram_chance") == 0.3
def test_tick_safely_default_wing_unchanged(monkeypatch):  # records 0.3
```

`tests/host/test_qb_wings.py` (append, using the file's `world` fixture and helpers):
```python
def test_enemy_wing_takes_commander_temperament(world):
    # enemy group of two Bird of Prey (Klingon); start the battle;
    # assert _wing_for(panel, <enemy group index>).temperament == "Klingon"
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_instincts_wing.py tests/host/test_qb_wings.py -v` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.** `arm_chain` calls `refresh(wing, _find_anywhere(wing.commander))` after setting the commander; the handover block calls `refresh(wing, ship_of(commander))` when the commander changes to a live ship. `tick_safely` does `with dials.overlay(temperaments.get(wing.temperament).dials): tick_wing(wing)`; the Context passes `score_mult=temperaments.get(wing.temperament).score_mult`. Leaderless wings keep their last temperament (their desperation reads `ram_chance`/`desperate_hull` through the overlay).
- [ ] **Step 4: Run** the two test files plus `tests/unit/test_wings_service.py tests/unit/test_wings_roster.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(instincts): wings fight with their commander's temperament`.

---

### Task 6: "Species instincts" switch in the Quick Battle setup

**Files:**
- Modify: `engine/quickbattle/scenario.py:68` (`Scenario.instincts: bool = True`), `:189` (`to_json` adds `"instincts"`), `:252-255` (`from_json`: missing key → True; non-bool → `_req` fails `"bad instincts"`), `:272` (`_strip_ids` carries it), `:419` (`BattlePlan.instincts: bool = True`), `:475` (`battle_plan` passes it); `engine/ui/quick_battle_setup_panel.py:439` (payload `"instincts"`), `:786-795` (`_on_instincts`, same shape as `_on_wings`), `:849` (dispatch `"instincts": _on_instincts`); `native/assets/ui-cef/js/quick_battle_setup.js:496-512` (a second row in the battle strip), `:812` (`case 'instincts'`); `engine/quickbattle/wings_qb.py` (replace the Task 5 `getattr` with `plan.instincts`)
- Test: `tests/unit/test_quick_battle_setup_panel.py`, `tests/ui/test_qb_victory_view_js.py`, plus the scenario round-trip test file that covers `"wings"` today (find it with `grep -rln '"wings"' tests/unit`)

**Interfaces:**
- Produces: `Scenario.instincts`, `BattlePlan.instincts`, payload key `instincts`, page event `quick-battle-setup/instincts:on|off`.

Row copy (exact): label **`Species instincts`**, hint **`Each species fights in its own way`**, button `On`/`Off` with class `cp-toggle` (+ `cp-toggle--on`), `data-action="instincts"`. `qbsBattleRow(wings, instincts)` returns both rows; render passes `s.instincts !== false`.

- [ ] **Step 1: Write the failing tests**

```python
def test_instincts_switch_flips_scenario_and_payload(panel):   # mirror test_wings_switch_flips_scenario_and_payload
def test_instincts_switch_rejects_unknown_arg(panel):          # "instincts:maybe" -> False
def test_older_preset_has_instincts_on():                      # from_json without the key -> True
def test_instincts_round_trip():                               # Off -> to_json -> from_json -> Off
```
`tests/host/test_qb_wings.py`: `test_instincts_off_wing_is_default(world)` — the Task 5 Klingon battle after `panel.dispatch_event("instincts:off")`; the enemy wing's temperament is `"Default"`.

JS (`tests/ui/test_qb_victory_view_js.py`, beside the `>Wing commanders<` test): `">Species instincts<" in s["battle"]`, and a click on `["qbs-vc-battle", "instincts", "off"]` sends `quick-battle-setup/instincts:off`.

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_quick_battle_setup_panel.py tests/ui/test_qb_victory_view_js.py -v` (+ the scenario file) — Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same files plus `tests/host/test_qb_wings.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(quickbattle): Species instincts switch`.

---

### Task 7: "instincts" developer dial group

**Files:**
- Create: `engine/instincts/dials.py`
- Modify: `engine/host_loop.py:12258` (register beside `_wing_dials.register()`)
- Test: `tests/unit/test_instincts_dials.py`

**Interfaces:**
- Consumes: `dev_dial_groups.register_group(name, order, get_dials, step, label)`; `temperaments.names/get/set_override` (Task 2).
- Produces: group `"instincts"`. Order: `"temperament"`, then `"x:" + d` for the twelve stock decisions in registry order, then `desperate_hull, ram_chance, withdraw_odds, withdraw_wing_frac, odds_ratio, guard_count, heavy_fire_frac, heavy_fire_attackers, rotate_out_shield, rotate_out_hull, rotate_cap_frac, leash_gu, leash_slack_gu, disable_threat, secondary_share`. Label = the selected temperament's name. Stepping `temperament` cycles `names()` (wraps); stepping `x:<d>` changes that multiplier by 0.1 (min 0.0, max 5.0); stepping a dial uses the wing dial's own `_STEP`/`_MIN`/`_MAX` (via `engine.wings.dials.step` on a dict of the effective values). Values shown are the selected temperament's effective values (override else wing default; multiplier default 1.0). Changes go through `set_override`; not persisted.

- [ ] **Step 1: Write the failing tests**

```python
def test_registers_group_with_label():
def test_temperament_dial_cycles_and_wraps():
def test_multiplier_step_sets_override():   # select Klingon, step x:protect up -> 0.6
def test_dial_step_respects_wing_clamp():   # ram_chance at 1.0 steps up -> stays 1.0
def test_default_temperament_is_tunable_and_reload_clears():
```

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_instincts_dials.py tests/unit/test_dev_dial_groups.py -v` — Expected: new FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same — Expected: PASS.
- [ ] **Step 5: Commit** `feat(instincts): developer dial group`.

---

### Task 8: Temperament signatures, docs, cheap guards

**Files:**
- Test: `tests/unit/test_instincts_signatures.py`
- Modify: `CLAUDE.md` (one table row "Species instincts" after the Wing leaders row: files, spec, switch, env vars, dial group, ⚠️ phase 1 = wing level only, ⚠️ not live-verified), `docs/superpowers/specs/2026-11-13-species-instincts-design.md` (Status line: "Phase 1 built on feat/species-instincts-p1")

**Interfaces:**
- Consumes: everything above. No new production code.

- [ ] **Step 1: Write the signature tests** — each builds one decision `Context` (helpers copied from the decision test files), runs `pick` under `dials.overlay(t.dials)` with `ctx.score_mult = t.score_mult`, and asserts the temperament's signature against Default on the SAME context:

```python
def test_klingon_never_withdraws():         # Default picks withdraw; Klingon does not
def test_ferengi_withdraws_where_default_fights():  # a context at ours/theirs = 0.8 x withdraw thresholds: Default swarms, Ferengi withdraws
def test_dominion_never_withdraws():
def test_romulan_protects_under_lighter_fire():  # rates below Default's heavy-fire bar, above Romulan's: only Romulan protects
def test_federation_prefers_focus_face():   # current="swarm_weakest" (1.0 + 0.25 sticky); focus_face raw 1.2 wins today only by the challenger rule -- build one where it scores 1.0 (a face just under face_weak, other faces just at 0.6 is 1.2; use the not-current +0.2-less case) so Default keeps swarming and Federation (x1.8) picks focus_face
def test_kessok_disables_a_stronger_target():  # target strength 1.2x ours: Default does not disable (threshold 1.5), Kessok does
def test_cardassian_regroups_sooner():      # most members 200 GU from the anchor: past Cardassian leash+slack (120+50) but inside Default's (200+100): only Cardassian regroups
def test_default_matches_no_instincts():    # for each context above: Default pick == pick with no overlay and empty score_mult
```

Each test's context is the builder's to construct from the decision code; the assertion is the signature named.

- [ ] **Step 2: Run** `uv run pytest tests/unit/test_instincts_signatures.py -v` — Expected: PASS (if one fails, the starting value in `temperaments.json` is too weak for spec §1's "significant": raise it, note the change in the commit message).
- [ ] **Step 3: Write the docs rows** listed above.
- [ ] **Step 4: Run the cheap tree guards** `uv run pytest tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py` — Expected: PASS.
- [ ] **Step 5: Commit** `test(instincts): temperament signatures; docs`.

---

## After Task 8

Hand to Mark for a live pass (`--developer`, Quick Battle, one enemy group per temperament against a mixed player group; `DAUNTLESS_INSTINCTS_LOG=1 DAUNTLESS_WINGS_LOG=1`). His tuning lands in `temperaments.json`. Then write the Phase 2 plan (ship-level layer).
