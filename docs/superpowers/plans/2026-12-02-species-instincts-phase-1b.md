# Species Instincts Phase 1b Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Per-temperament preferred range for Quick Battle wing members, and the Ferengi sacrifice withdraw.

**Architecture:** Range: a scoped change around the existing wing CreateAI wrapper (`wings_qb._create_ai`) that scales every `Conditions.ConditionInRange` distance created during that one ship's AI build and, for `keep` style, builds `FedAttack` in place of `NonFedAttack`. Sacrifice: a `sacrifice` wing dial that lets `Withdraw` trigger on a hammered non-commander member, which stays and fights.

**Tech Stack:** Python 3.11, pytest. SDK scripts are never edited.

**Spec:** `docs/superpowers/specs/2026-11-13-species-instincts-design.md` §10 (Phase 1b). Phase 1 context: §6, and the CLAUDE.md "Species instincts" row.

## Global Constraints

- Instincts Off, or a `Default` temperament: byte-identical to today (no patch installed, no dial read differs).
- Wing members only (wings_qb `_owned`); a lone ship fights stock.
- Quick Battle only; campaign untouched.
- Any patch is for the duration of one CreateAI call and restored on every exit path, exceptions included.
- `engine/instincts/temperaments.json`: unknown keys stay REJECTED by the loader; the new `range` key is validated (style in {"close","keep"}; `scale` in (0, 4]; `reach` in (0, 1]).
- Never run whole pytest suites or either gate; run only the focused files named in each task plus `tests/docs tests/unit/test_path_indirection.py tests/unit/test_install_write_guard.py tests/unit/test_gate_tiers.py`.
- Banned git: `git checkout -- <path>`, `git checkout .`, `git restore`, `git stash`, `git clean`, `git reset --hard`, `git add -A`, `git add .`. Stage explicit paths only.
- Run python as `env -u VIRTUAL_ENV uv run ...`.

## Review Focus

1. The ConditionInRange patch leaking past its CreateAI (an exception mid-build, a nested CreateAI for another ship: CloakAttackWrapper builds BasicAttack inside BasicAttack for the SAME ship).
2. A ship with no phaser/pulse bank under `keep` (stock distances, logged, no crash).
3. Late arrivals (`ship_arrived` → their CreateAI) get the same range treatment as initial members.
4. The sacrifice stayer with an empty target group (it must have its attackers to shoot).
5. A sacrifice while the player commands the wing, or during cooldown: no trigger.

---

### Task 1: Preferred range

**Files:**
- Create: `engine/instincts/attack_range.py`
- Modify: `engine/instincts/temperaments.py` (Temperament gains `range: Mapping | None = None`; loader validates `range`)
- Modify: `engine/instincts/temperaments.json` (Klingon, Cardassian `{"style":"close","scale":0.5}`; Romulan `{"style":"keep","reach":0.7}`; Ferengi `{"style":"keep","reach":0.9}`)
- Modify: `engine/quickbattle/wings_qb.py:_create_ai` (wrap `orig(...)` in the range context)
- Modify: `engine/wings/roster.py` (Member gains `keep_gu: float | None = None`), `engine/wings/brain.py` (slot standoff for a member with `keep_gu`: `0.75 x keep_gu`, i.e. the band middle; `keep_gu` = `r x longest`), `engine/wings/tree.py` (add `longest_beam_range(pShip)`: the MAX over the same banks `beam_range` reads, or None)
- Test: `tests/unit/test_instincts_attack_range.py` (new), additions to `tests/unit/test_instincts_temperaments.py`, `tests/host/test_qb_wings.py`

**Interfaces:**
- Produces: `attack_range.profile_for(ship) -> tuple[str, float] | None` (style, scale `s`; None for instincts Off, Default, no `range` entry, or `keep` with no beam); `attack_range.building(ship)` context manager, a no-op when `profile_for` is None. Inside: `App.ConditionScript_Create` multiplies the distance argument of `"Conditions.ConditionInRange"` by `s` (all other conditions untouched); for `keep`, a build of `NonFedAttack` runs `FedAttack.CreateAI` with the same arguments.
- Consumes: Phase 1 `engine.ship_catalog.species_of`, `temperaments.for_species`, `temperaments.get`, `switch.enabled()`, `switch.log`.

- [ ] **Step 1: Failing tests** in `tests/unit/test_instincts_attack_range.py`, with fake ship / fake App surface:
  - `test_close_scales_every_in_range_distance`: Klingon ship, build creates ConditionInRange at 100 and 200 → created with 50 and 100.
  - `test_other_conditions_untouched`: a `Conditions.ConditionSystemDisabled` inside the build keeps its args.
  - `test_keep_builds_fedattack_with_scaled_bands`: Ferengi ship, longest beam 180 → `s = 0.9*180/100 = 1.62`; a NonFedAttack build runs FedAttack.CreateAI with the same args; FedAttack's 100 GU "too far" condition created at 162.
  - `test_keep_without_beams_is_stock`: no phaser/pulse banks → `profile_for` None, nothing patched, one log line.
  - `test_default_and_off_patch_nothing`: Default temperament, and instincts Off → `App.ConditionScript_Create` is the original object inside `building`.
  - `test_patch_restored_after_exception`: the build raises → original `ConditionScript_Create` (and module CreateAI) restored.
  - `test_nested_build_same_ship_scales_once`: CloakAttackWrapper-style nesting (building inside building for the same ship) → distances scaled once, not twice.
- [ ] **Step 2:** Run `env -u VIRTUAL_ENV uv run pytest -q tests/unit/test_instincts_attack_range.py` → FAIL (module missing).
- [ ] **Step 3:** Implement `attack_range.py`, the `range` field + validation, the `_create_ai` hook, `longest_beam_range`, `Member.keep_gu` (set in `_create_ai` from the profile: `reach x longest`) and the slot standoff override in brain where `attack.holder_standoff` is called. Find how BasicAttack's `__import__("NonFedAttack")` resolves under our SDK loader before choosing how to redirect it; redirect ONLY within `building`. Log `[instincts] <ship> range <style> x<s> (longest <g> GU)` once per ship via `switch.log`.
- [ ] **Step 4:** Temperament loader tests: `range` accepted for the four entries; bad style / out-of-range `scale`/`reach` / unknown sub-key rejected.
- [ ] **Step 5:** Host test in `tests/host/test_qb_wings.py`: a QB plan with a 2-Galor wing and a 2-Marauder wing through the real SDK QuickBattleAI build → every ConditionInRange in a Galor's tree is half its stock distance; a Marauder's tree is FedAttack's (it has the too-close condition) at the scaled distances; instincts Off → stock distances. Late arrival (`ship_arrived`) gets the same.
- [ ] **Step 6:** Run the focused files + the cheap guards → PASS.
- [ ] **Step 7:** Commit with explicit paths: `feat(instincts): preferred range per temperament`.

### Task 2: Ferengi sacrifice

**Files:**
- Modify: `engine/wings/dials.py` (`sacrifice`: DEFAULTS 0.0, _STEP 1, _MIN 0, _MAX 1)
- Modify: `engine/wings/decisions.py` (`Choice.stay: Optional[str] = None`; `Withdraw.score/choose`)
- Modify: `engine/wings/brain.py` (the stayer is not a withdrawer; target group = the stayer's attackers in reach while a sacrifice withdraw runs; log `sacrifice <ship>` once when it starts)
- Modify: `engine/instincts/temperaments.json` (Ferengi dials `"sacrifice": 1`)
- Test: `tests/unit/test_wings_decisions_instincts.py` or a new `tests/unit/test_wings_sacrifice.py`; `tests/unit/test_instincts_signatures.py` (a Ferengi signature); a brain-level test beside the existing withdraw brain tests (find them with `grep -rln "withdraw" tests/unit tests/host | grep wings`).

**Interfaces:**
- Produces: `Choice.stay` (the stayer's name or None). Withdraw with `stay` set is still `withdraw=True`.
- Consumes: `protect.attackers_of`, `ctx.rates`, `ctx.withdraw_since`, `ctx.withdraw_cooldown_until`, `ctx.player_commands`, the wing commander (`ctx.anchor` is the commander's view for a led wing; confirm in `brain.py` where Context is built).

- [ ] **Step 1: Failing tests:**
  - `test_sacrifice_off_by_default`: Default dials, a non-commander member losing 0.2 in the window with an attacker in reach → not withdraw (whatever Default picked before is unchanged).
  - `test_ferengi_sacrifice_withdraws_and_leaves_the_hammered_ship`: with Ferengi's overlay, same context → `withdraw`, `choice.stay == "<member>"`.
  - `test_attacker_count_alone_is_not_hammered`: rate 0, three attackers → no sacrifice.
  - `test_commander_is_never_the_sacrifice`: only the commander is hammered → no sacrifice trigger (stay None; ordinary withdraw rules unchanged).
  - `test_no_sacrifice_in_cooldown_or_under_player_command`.
  - Brain: the stayer keeps a non-empty target group holding its attacker(s) and is not pushed `withdraw`; the others are; log line once.
- [ ] **Step 2:** Run them → FAIL.
- [ ] **Step 3:** Implement. A sacrifice withdraw ends by the existing end rules; when it ends the stayer simply rejoins like any member.
- [ ] **Step 4:** Run the focused files + `tests/unit/test_instincts_*.py tests/unit/test_wings_*.py` + cheap guards → PASS.
- [ ] **Step 5:** Update the CLAUDE.md "Species instincts" row (one sentence: Phase 1b range + Ferengi sacrifice; spec §10). Commit with explicit paths: `feat(instincts): Ferengi sacrifice withdraw`.
