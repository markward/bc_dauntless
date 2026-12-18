# Species instincts — design

Date: 2026-11-13. Status: Phase 1 built on feat/species-instincts-p1, first live play test 2026-12-02 (tuned); Phase 1b (§10) added after it; later phases not built. Builds on the wing leaders
programme (`2026-11-09-wing-leaders-programme-design.md` and phases A-D),
which is merged.

## 1. Intent

Today every Quick Battle opponent fights the same way whatever its species.
Mark wants a fight against a species to **feel like that species**: a player
should be able to tell Romulans from Klingons from the Dominion by watching
what the ships do, before checking who they are.

Success is **many visible behaviours**. Mark named no failure mode; the risk
he cares about is too few of them, or shifts too small to notice. Every
instinct is a probability, not a rule, but the shift must be **significant**:
a crippled Klingon should almost always press on, not merely run a little
less often than everyone else.

This is a deliberate gameplay divergence from BC, like the wing leaders it
builds on.

## 2. Goals, non-goals, anti-goals

Goals:
- Eight **temperaments**, each with behaviour you can see in one fight.
- Every ship's **species** is resolved reliably, stock and mod, and maps to
  a temperament through a data table.
- Instincts act at two levels (§4): the wing's group decisions, and each
  ship's own.
- Mods can map their species to a temperament, and add a temperament,
  without touching engine code.

Non-goals:
- Campaign missions. Missions that build their own AI are untouched, as
  with wings. The scope is Quick Battle.
- The player's own ship: the player is never driven by instincts.
- A temperament per species. Mark: the long tail of Trek species (Gorn,
  Hirogen, Reman, Son'a, Tholian, Species 8472, ...) "can be adequately
  described behaviourally by the ones we have". They map onto the eight.
- Difficulty balancing. Instincts change how a side fights, not how hard
  it is; the AI level slider stays the difficulty knob.

Anti-goals (failure even if it technically works):
- Shifts so subtle that two species still look the same in a fight.
- Behaviour that only shows up in a log, never on screen.

## 3. The eight temperaments

Six from BC's stock species, two from mods. Each is named after the species
that defines it. "Mark" marks his own words; everything else in the
Behaviour column is a direction for the builder, tuned live with Mark.

| Temperament | Character | Behaviour |
|---|---|---|
| **Federation** | Coordinated (Mark) | Ships time their attacks together. Focus a weak shield face, envelop and disable all weighted up; reinforce allies readily. **New:** a timed volley (§5.4). A crippled ship warps out (§5.6; BC's own `WarpBeforeDeath` is the obvious start, unused in QB today). |
| **Klingon** | Brute force; more likely to die in battle than escape (Mark) | Swarm the weakest weighted well up. Withdraw effectively never. Falling back to recharge shields rare. A crippled ship rams far more often than it flees. Protect weighted down. |
| **Romulan** | Baits enemies into traps, cloaks, flanks, protects the leader (Mark) | Protect and guards weighted well up (more guards, a lower threat bar). Flank and feint weighted up: feint already means "draw an enemy onto an allied wing", which is the trap. **New:** cloaked ambush (§5.3). A crippled ship escapes (§5.6) rather than dying. |
| **Cardassian** | Stays close together, works in small groups of 3 or 4 (Mark) | **New:** a group splits into packs of 3-4 (§5.2), each a tight wing with its own target; tighter leash. |
| **Kessok** | Reluctant, defensive (Claude's proposal; Mark did not change it) | **New:** dormant until fired on OR an enemy comes close (§5.1, proximity trigger). Disables rather than destroys (BC's `DisableBeforeDestroy` on, Disable weighted up). Breaks off once no threat is near; never chases past its leash. |
| **Ferengi** | Opportunist; way more likely to flee (Mark) | Prefers crippled and isolated targets (swarm weakest up, SelectTarget hull weight up). Withdraws early. A damaged ship flees at a much higher hull level than anyone else, then warps out (§5.6), and almost never rams. |
| **Dominion** | No sign of self-protection, total focus on the objective (Mark) | Never withdraws or falls back. A crippled ship rams. The objective (§5.5) holds the primary: no retargeting off it while it lives. |
| **Borg** | More patient; attacks only on a real threat, which is weapons fire (Mark) | **New:** dormant until fired on (§5.1). Never withdraws. |

A ninth, **Default**, is today's behaviour exactly. Unmapped species, and
Civilian / Neutral, use it.

## 4. Two levels

**Wing level.** What a group decides together: the wing decision scores and
thresholds, the target plan, guards, the Cardassian split, the Romulan
ambush, the Federation volley. Set by the **wing commander's species**. When
the chain of command passes to a new commander, the wing takes the new
commander's temperament (Claude's call).

**Ship level.** What each ship decides for itself: flee or ram when
crippled, warping out, dormancy, BC's per-ship AI flags (§6.4). Set by the
**ship's own species**. In a mixed group a Ferengi ship under a Klingon
commander follows Klingon orders and still bolts when crippled (Mark agreed).

Ship-level instincts apply to **every** non-player QB ship, including:
- a ship in a wing that still has its leader. Today desperation runs only
  for leaderless wings (`engine/wings/brain.py:324-327`); that gate goes.
- a ship in no wing. One-ship groups fight with stock AI (Mark 2026-11-13,
  `wings_qb.py` "a lone ship fights stock"); they keep stock AI and gain
  only the ship-level layer, so ship level must work without a wing.
- every ship when "Wing commanders" is Off (Claude's call: the two switches
  are independent; instincts On with wings Off = ship level only).

Both sides get instincts, so the player's Klingon escorts fight like
Klingons.

**Default stays today's, exactly** (Claude's call). A Default ship keeps
today's leaderless-only desperation and a lone Default ship stays pure
stock AI: the per-ship layer runs only for ships whose temperament is not
Default. So an all-Default battle with instincts On replays byte-identical
to instincts Off, which is a cheap regression test.

**SelectTarget weights are ship level** (Claude's call): each ship's own
species sets them, in a wing or not. The wing's target PLAN (primary,
secondaries) still comes from the commander; the weights only shape how a
ship rates within what it is allowed to pick. A Ferengi under a Klingon
commander still leans to crippled ships.

## 5. New behaviours

Everything else in §3 is weights on decisions that exist. These six do not
exist yet.

### 5.1 Dormancy (Borg, Kessok)

A dormant ship does not attack: it holds position (or drifts as stock does
with no target) and fires on nobody. It wakes on its temperament's trigger:
- Borg: any weapons fire hits this ship **or any Borg ship in its wing**
  (Claude's guess, Mark did not object). Fire from anyone counts, the
  player's or an AI ally's.
- Kessok: the same, or an enemy within a proximity radius (a dial).

Once awake, the ship attacks only its **threat list**: the ships that fired
on it or its wing (Kessok: plus those that came inside the radius). When the
threat list is empty (destroyed, out of the set, beyond the leash) it goes
dormant again (Claude's call: "patient" reads as returning to rest, not
staying aggressive for the battle).

Consequence to accept: a Quick Battle against only Borg that the player
never fires on never ends unless a timer condition ends it. That is the
temperament working.

### 5.2 Cardassian packs

When a wing's commander is Cardassian, the group splits into packs at
arming: `ceil(n / 4)` packs, sizes as even as possible (5 → 3+2, 6 → 3+3,
7 → 4+3, 8 → 4+4, 9 → 3+3+3, 10 → 4+3+3). A group of 4 or fewer stays one
pack. Each pack is a wing of its own (own commander, own target group),
on the same side, so phase D's ally sharing makes them allies. Packs get a
tighter leash. Which ships go in which pack is the builder's call; nearest
together at arming is the obvious rule.

### 5.3 Romulan cloaked ambush

A wing decision for Romulan wings that have not yet made contact: members
with a cloak cloak, close on the target group unseen, and decloak together
on its flank or rear to open fire as one. Members without a cloak (a mod
ship) hold back with the commander and join on decloak. BC's own
`CloakAttack` keeps running per ship afterwards. Register it through
`decisions.register` (`engine/wings/decisions.py:747`).

### 5.4 Federation timed volley

When a Federation wing has attack slots on one target, members hold their
torpedoes until the slotted ships are in position and fire together, so the
torpedoes land as one strike on the chosen face. Beams are not held. A
timeout releases the hold so a ship never sits silent. (Claude's reading of
"co-ordinate attacks"; the weight shifts in §3 carry the rest.)

### 5.5 Objective (Dominion)

In Quick Battle the objective is a ship on the opposing side's Victory or
Defeat "ships destroyed" list, which wings already read through
`km_priorities` (`engine/quickbattle/wings_qb.py:158`). For Dominion wings
that ship holds the primary until it dies. With no listed ship, the current
primary is the objective: no retargeting off it while it lives.

### 5.6 Escape: a crippled ship leaves the battle for good

Several temperaments escape (Federation, Romulan, Ferengi). Mark,
2026-11-13, agreeing to Claude's proposal:
- **Escaping means warping out.** A fleeing ship flees until clear of the
  fight, then warps away; a crippled Federation ship warps out directly.
  Once gone it is **out of the battle** and never returns.
- **It counts as removed for "all enemies destroyed".** The battle is won
  when no enemy is left in it, destroyed or escaped. Friendly escapees
  likewise stop counting as present. Today `battle_end` settles only on
  ShipDestroyed (`engine/quickbattle/battle_end.py`), and the stock blind
  warp parks a ship hidden in the `"warp"` set without destroying it
  (`engine/appc/warp.py`), so a new "escaped" path is needed there and in
  the enemy count.
- **The player sees it:** the warp-out flash and a "<ship> has warped out"
  line.
- **A ship on a Victory or Defeat list never warps out.** It may flee and
  regroup but stays in the battle, so "destroy X" and "protect X" keep
  their meaning.
- **Wing withdraw is unchanged:** today's temporary pull-back, back within
  `withdraw_max_s`. Only an individual crippled ship leaves for good.
- Today's flee is permanent once set (`engine/wings/brain.py:1147`); under
  instincts, a flee by an escaping temperament ends in the warp-out, and a
  flee by a listed ship ends in a regroup.

Klingon, Dominion and Borg ships do not escape.

## 6. How it is built (decided parts)

### 6.1 Species resolution

One shared helper in `engine/ship_catalog` answers "what species is this
ship", moved from `GetSpeciesName` in
`engine/compat/fx_api/NanoFX_Lib.py:111` (which then calls it), in order:
1. the catalog entry's `species` (mods declare it on the ShipDef
   `dauntless` dict);
2. the Foundation `race` name (knows Dominion, Breen, Borg);
3. the stock species number's band (100s Federation, 200s Cardassian, 300s
   Romulan, 400s Klingon, 500s Kessok, 600s Ferengi, 715 Borg). Last,
   because mods reuse stock numbers (the LC Intrepid claims 103);
4. "Default".

`RACE_TO_SPECIES` (`engine/ship_catalog/catalog.py:392`) gains Dominion,
Breen and Borg so the catalog gate pre-fills them. Check that a variant
script resolves to its class entry's species (`entry()` matches `ship_id`
only; unverified).

### 6.2 Temperament data

Two data files, unknown keys rejected (the project convention):
- **species map**: species name (case-folded) → temperament. Seeded with the
  stock six, Dominion, Borg, and the long tail Mark agreed maps onto them:

  | Temperament | Species (Claude's first map) |
  |---|---|
  | Klingon | Klingon, Gorn, Hirogen, Nausicaan, Kazon |
  | Romulan | Romulan, Reman, Son'a, Suliban, Orion |
  | Cardassian | Cardassian |
  | Dominion | Dominion, Jem'Hadar, Vorta, Breen |
  | Borg | Borg, Species 8472, Tholian |
  | Kessok | Kessok |
  | Federation | Federation, Vulcan, Andorian, Tellarite, Bajoran, Maquis |
  | Ferengi | Ferengi |
  | Default | Civilian, Neutral, anything unmapped |

- **temperaments**: per temperament, (a) a score multiplier per wing
  decision, applied in `pick` (`engine/wings/decisions.py:782`); (b) wing
  dial overrides (`engine/wings/dials.py`); (c) ship-level fields (flee/ram
  hull threshold and ram chance, warp-out, dormancy trigger and radius);
  (d) BC AI keyword overrides (§6.4); (e) SelectTarget weights (§6.5); (f)
  switches for the new behaviours in §5.

A mod adds a species mapping and/or a whole temperament with its own data
file, loaded through the mod overlay. The exact location is the builder's
call; it must follow the BC content-path rules (resolved at use, never
`game`/`sdk` path segments).

### 6.3 Wing level

- The wing carries its temperament (set where `wings_qb.arm` sets
  `wing.side`, `engine/quickbattle/wings_qb.py:159`, and on commander
  succession). `Context` (`engine/wings/decisions.py:12`) gains it.
- Dials today are one global table read by `dials.get(name)` (97 call sites
  in `engine/wings/`). They become **the Default temperament's values**; a
  wing's read goes through its temperament's overrides. The "wings" dev dial
  group keeps tuning Default.
- Hard-coded literals a temperament needs to move get promoted to dials
  first (Feint/Screen 0.5/0.6 gates, guard strength 0.6, reserve commit 0.3
  hull and 2x advantage, the guard bump at 6+, face hysteresis 0.2).
- Randomness draws from the existing per-wing `wing.rng` (seeded from the
  wing id) so a seeded battle replays.

### 6.4 Ship level and BC's AI flags

- Desperation moves from a leaderless-only wing step to a per-ship check
  driven by each ship's temperament, for wing and wingless ships alike, at
  the wing brain's 1 Hz cadence. A ship-level RNG is seeded from the ship
  name.
- BC's `BasicAttack.CreateAI` takes per-ship keyword flags
  (`AI/Compound/BasicAttack.py:102-185` in the SDK): `WarpOutBeforeDying`,
  `DisableBeforeDestroy`, `UseCloaking`, `SmartShields` and the rest. The
  temperament may set flags at AI creation, through the QB AI module
  (`QuickBattleAI.CreateAI` passes `UseCloaking=1` and the AI level today).
  Explicit flags override BC's difficulty table, so a temperament flag must
  only ADD behaviour, never switch off one the difficulty grants (Claude's
  call: difficulty stays the difficulty knob).
- SDK scripts stay unedited: wrap at the engine boundary as wings do.

### 6.5 Target choice

SelectTarget's nine weights are already per instance and read natively
(`native/src/host/host_bindings.cc:7750`). Each ship's temperament sets
them (§4): for wing members alongside `fPopularityFactor`
(`engine/wings/tree.py:190`), for wingless ships through the ship-level
path.
⚠️ CLAUDE.md: only `fPopularityFactor` is touched today; widening that is
part of this work and must keep the native preprocessor A/B
(`tests/integration/test_native_ai_ab.py`) passing.

### 6.6 Switches, dials, logs

- Quick Battle setup: a **"Species instincts"** On/Off row beside "Wing
  commanders" (`engine/ui/quick_battle_setup_panel.py:787`,
  `native/assets/ui-cef/js/quick_battle_setup.js:496`), **On by default**,
  saved in presets like the wings switch. Off = today's behaviour,
  byte-identical.
- `DAUNTLESS_INSTINCTS=0` forces off, `DAUNTLESS_INSTINCTS_LOG=1` logs each
  instinct decision (mirrors `DAUNTLESS_WINGS*`).
- Dev dials: an "instincts" group on `/ L O` that tunes the temperaments
  live (layout is the builder's call).
- Anything new on a cadence goes in
  `docs/reference/engine/perf-cadences-and-latency.md`.

## 7. Constraints

- Quick Battle only; campaign untouched; the player never driven.
- Instincts Off must reproduce today's wings and stock AI exactly.
- Seeded battles stay deterministic.
- SDK and mod scripts keep running unedited (the phase 6 rule:
  divergence in AI is fine, scripts must still run).
- Python 1.5 rules apply only to text saved into mod/hardpoint scripts; the
  data files are engine data (JSON).
- Focused tests only during development (CLAUDE.md "Test gate").

## 8. Left to the builder

- Starting numbers for every temperament. The bar is §1's "significant":
  each temperament's signature should show in most fights, not some.
- Phase order. A natural one: (1) species resolution + data + switch +
  the weight-only parts of every temperament; (2) the ship-level layer for
  all ships; (3) Cardassian packs; (4) dormancy; (5) Romulan ambush;
  (6) Federation volley. Each phase ends with Mark trying it in game.
- Headless proof per temperament: seeded scenarios that show the signature
  statistically (a Klingon wing never withdraws, Ferengi flee at higher
  hull, a Borg wing never fires first, Cardassians arm as packs).
- Pack assignment, ambush approach geometry, volley timeout, the dev dial
  layout, the mod data file location.

## 9. Calls Claude made (for Mark to check)

1. Wing temperament follows the commander on succession.
2. The two QB switches are independent; instincts On + wings Off = ship
   level only.
3. Dormant ships return to dormancy when their threat list empties.
4. Borg wake as a wing, on fire from anyone.
5. A temperament's BC AI flags only add behaviour; difficulty still decides
   the rest.
6. The Federation timed volley as the "coordinated" signature.
7. Cardassian pack sizes for 5 (3+2) and the split formula.
8. The long-tail species map in §6.2.
9. Default is today's behaviour exactly, ship level included (§4).
10. SelectTarget weights follow each ship's own species (§4).

## 10. Phase 1b: preferred range and the Ferengi sacrifice (Mark, 2026-12-02)

Added after Mark's first play test (4 Birds of Prey, then 3 Marauders). Wing
members only, like Phase 1 (a lone ship fights stock); Quick Battle only;
nothing changes with instincts Off or for a Default temperament.

### 10.1 Preferred range

Mark: "Klingons and Cardassians should prefer close range, Romulans medium
range, Ferengi long distance."

Today BC decides range per ship at AI creation. `BasicAttack.CreateAI` picks
`FedAttack` for Federation ships and `NonFedAttack` for everyone else
(`AI/Compound/BasicAttack.py:36-49` in the SDK); a cloaking ship goes
through `CloakAttackWrapper`, which builds BasicAttack again plus
`CloakAttack`.
- `NonFedAttack` closes in: close band ~100 GU (circle), mid ~200 (follow),
  long (move in).
- `FedAttack` keeps a distance: backs off inside ~50 GU (too close), closes
  beyond ~100 GU (too far), with close/mid bands at ~150/200.
- Every one of these distances reaches the tree through one call,
  `App.ConditionScript_Create("Conditions.ConditionInRange", ..., <distance>,
  ...)`, created during that ship's CreateAI (`CloakAttack` has its own
  fixed 200/50/100 the same way).

A temperament may carry a `range` entry:
- `{"style": "close", "scale": s}`: every ConditionInRange distance created
  while that ship's AI is built is multiplied by `s`. Klingon and Cardassian
  `s = 0.5` (NonFedAttack circles inside ~50 GU, ~9 km).
- `{"style": "keep", "reach": r}`: the ship is built with `FedAttack` in place
  of `NonFedAttack` (same arguments; both are `CreateAI(pShip, *lpTargets,
  **dKeywords)`), and every ConditionInRange distance is multiplied by
  `s = r x longest / 127.5`, where `longest` is the ship's LONGEST phaser or
  pulse bank max-damage distance (torpedoes and tractors excluded). 127.5 is
  FedAttack's stock "too far" on average: `100.0 + Random(-15, 10)`, and the
  SDK's `Random` lambda adds |fMin|, so 115-140 GU. So FedAttack's "too far"
  lands on `r x longest` on average, keeping BC's own ratios (Claude's call
  2026-12-02, after the build found the offset). Romulan `r = 0.7`, Ferengi `r = 0.9`. A ship
  with no phaser or pulse bank keeps stock distances (logged).

**Claude's call (ruling 2026-12-02):** distances are relative to each ship's
own weapon reach, not fixed kilometres. The first proposal (Ferengi at
35-45 km) sat far outside a Marauder's reach: it would never fire.
Longest phaser/pulse reach, measured through the build: Galor 40 GU,
Warbird 80, Marauder 100 (the 180 GU entries in their hardpoints are not
phaser or pulse banks).

**A cloaking `keep` ship (fix after Mark's play test, 2026-12-02):** while
its cloak works it flies `CloakAttack`, not FedAttack (CloakAttackWrapper
runs the BasicAttack branch only while the cloak is disabled). CloakAttack
is a hit-and-run cycle: a torpedo run in until within 50 GU, break off to
100 GU, cloak, come back (intercept beyond 200). The reach scale pulled
that run IN (Warbird x0.44: 22 / 44 GU; Mark: "the romulans were really
close most of the battle"). Its distances are instead multiplied by
`r x longest / 50`, so the run's nearest point is the keep distance and it
breaks off to twice that (Warbird: 56 / 112 GU). Told apart by the
BuilderAI's module name; logged once per ship
`[instincts] <ship> cloak attack x<c> (nearest <g> GU)`. A `close` ship's
CloakAttack takes its close scale like every other distance (Bird of Prey:
25 / 50 GU).

Wing attack slots (focus_face, envelop, disable) set their own standoff
(`attack.holder_standoff`: 0.8 x the SHORTEST beam, clamped to
[attack_standoff_min_gu, attack_standoff_gu]). For a `keep` member the slot
standoff is instead the middle of its band, `0.75 x r x longest`, so a slot
does not drag a Ferengi into brawling range. `close` members keep today's
slot standoff (it is already close).

Mechanism: the wings already wrap each member's QB AI module CreateAI
(`engine/quickbattle/wings_qb.py:_create_ai`, which swaps
`App.ObjectGroup_FromModule` for the call). The range change is applied in
the same place, for the duration of that one call only, restored on any
exception, and logged once per ship:
`[instincts] <ship> range <style> x<s> (longest <g> GU)`.
SDK scripts stay unedited.

### 10.2 The Ferengi sacrifice

Mark: "trigger the flee behaviour in the Ferengi ships when one of their
number is getting hammered (like a sacrifice play to let the other ships
get away)."

A new wing dial `sacrifice` (0 or 1; default 0, Ferengi 1). With it on,
Withdraw also triggers when a member that is NOT the commander is getting
hammered: an attacker within engage_gu and at least heavy_fire_frac of its
strength lost in the heavy-fire window (real damage; the attacker count
alone does not count). The withdraw is the existing one (score 2.5, the
same end rules, cooldown and player-command rules), except:
- the hammered ship stays behind and keeps fighting: it is not a
  withdrawer, and the wing target group holds the enemies attacking it so
  its stock AI has someone to shoot;
- it is logged `[wings] <wing> sacrifice <ship>`.

**Claude's call:** the commander is never the sacrifice. A hammered
Ferengi commander gets no special treatment; the ordinary withdraw rule
still applies to the whole wing.

**After Mark's play test (2026-12-02; approved "yes"):** the Ferengi
withdrew at first contact (withdraw_wing_frac 0.95: 5% lost), nobody was
hammered yet so nobody stayed, and the 120 s cooldown then locked any
sacrifice out. Now:
- Ferengi `withdraw_wing_frac` 0.75: the ordinary withdraw waits for a
  quarter of the wing's strength gone; the sacrifice is the early way out.
- A sacrifice may start inside the withdraw cooldown (never under player
  command), but only ONE sacrifice per cooldown cycle (`Wing.sacrifice_spent`,
  reset when a withdraw starts outside the cooldown). Review 2026-12-02: a
  sacrifice's start test is the exact opposite of a running withdraw's odds
  end test, so without this it restarted the tick after it ended, defeating
  `withdraw_max_s` and the cooldown.
- A running withdraw with no stayer takes a member hammered later; **one
  stayer per withdraw** (Claude's call after the same review): once one is
  picked, a dead or released stayer is not replaced, so the rest get away
  instead of being turned back one by one.
- Hammered needs an attacker within engage_gu of the MEMBER (was: of the
  anchor), the same reach that releases an idle stayer, so a released
  stayer is not picked again next tick.
- New wing dial `withdraw_short_s` (5 s): a withdraw (any temperament)
  that ends sooner re-arms after that long instead of the whole cooldown
  (a 1 s Romulan withdraw had spent 2 minutes). Only once in a row
  (`Wing.short_rearmed`): the odds count enemies near the anchor, so a
  withdraw can end early just by running, and unlimited short re-arms would
  cycle every ~6 s (review 2026-12-02).
- The cloak scale is tied to its own ship: a range scope for another ship
  opened during a CloakAttack activation keeps that ship's scale.
