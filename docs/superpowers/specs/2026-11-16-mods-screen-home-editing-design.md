# Mods screen home mode: editable ship details — Design

Amends `2026-10-01-mod-ships-screen-design.md` (D10 and "Not in scope:
editing an already-complete ship's metadata").

## Intent

A player who reaches the Mods screen through pause → **Quit and Manage Mods**
(or `--mods`) can change any detail of a mod ship that the first-import gate
lets them fill in: title, variant of, class default, era, role, species,
playable. **Playable** is the one players change most often. Today home mode
is read-only, and the only workaround (delete the ship's `zz_Dauntless_*.py`
file so the gate asks again) is not something a player can be expected to do.

## Goals / non-goals

- Goal: every gate-editable field is editable in home mode, with the gate's
  own controls and rules (one-click Playable toggle, ticked-row bulk edit,
  mod tick box, class-default star, validation).
- Goal: only ships the player changed are written.
- Non-goal: a "reset to the mod's own values" control (later mod-manager
  phase; today, delete the ship's `zz_` file).
- Non-goal: enabling/disabling mods.
- Anti-goal: a home-mode edit that boots the game with an invalid ship, or
  that silently rewrites ships the player did not touch.

## Approaches

- **A. Edit in place; Play saves (chosen).** Home rows are editable like the
  gate's; Play becomes Save and Play once something changed. One behaviour to
  learn, Playable stays one click, nearly all reuse.
- B. Edit in place plus a separate Save button. Rejected: a third footer
  button and an unsaved-changes state, for a screen that only exists between
  a relaunch and play.
- C. Per-row Edit button. Rejected: extra clicks for the commonest job and
  awkward bulk edits.

## Design

- **Rows.** `run_mods_screen` builds home mode with every mod ship as an
  editable row (`ModsScreenPanel(mode="home", editable=<all mod ships>,
  readonly=[])`). Values come from the record; home mode does not fill in
  `catalog.suggestions` (the ships are already complete, and a suggestion
  would count as a change). No read-only rows ⇒ no locked class defaults: the
  star may move. Header stays "Mod Ships"; the intro says details can be
  changed and are saved into each mod's folder on Save and Play.
- **Changed.** A row is changed when the answers it would write differ from
  the answers it would have written when the screen opened (same
  `MANDATORY` + `variant_of`/`class_default` computation the gate's Continue
  uses, with the resolved default flags). Moving the star changes both the
  old and the new default.
- **Footer.** Quit · status · Play. Status: "N ship(s) changed", or the
  existing incomplete/conflict message when a row is invalid. The button is
  **Play** with no changes and **Save and Play** with changes; it is disabled
  while any row is invalid (the gate's `_ready()`).
- **Save and Play.** Python re-validates; writes only the changed rows
  through the existing writer (`_write_rows` → `gate_writer.write_answers`),
  one `zz_Dauntless_<ship>.py` per ship holding the ship's full answer set
  (as the gate writes today; a later edit replaces the whole file); then the
  outcome is `play` and boot proceeds. A `GateWriteError` keeps the screen
  open with the red error line, as in the gate.
- **Play with no changes.** Boots, writes nothing.
- **Esc.** Does nothing while there are unsaved changes (Quit closes the
  whole game, so Esc must not discard edits by quitting; the gate already
  ignores Esc); like Play when there are none. (Revised with Mark
  2026-11-16; the first draft had Esc act as Quit.) Esc comes from the PAGE
  (`mods/esc`), never the host's raw key: a focused text field reverts and
  blurs (`text_capture.js`), an open picker closes, and only then does Esc
  reach Python.
- **Write failure.** Every ship in a failed batch stays "changed" until a
  later write succeeds, since earlier ships in the batch may already be on
  disk.
- **Unsaveable ships.** A mod ship with no `Foundation.ShipDef` attribute
  stays read-only (the writer has nothing to address).
- **Quit.** Exits without writing.

## Collapsed mods (added 2026-11-17)

A big install made the list too long to work with. Each mod's heading row
gets a ▸/▾ toggle; the list (both modes) is easy to scan.

- **Starts collapsed**, except: a mod with a row that needs details or has a
  conflict opens on its own and stays open (so the gate shows what it asks
  for, and fixing the last field doesn't snap the mod shut under the
  cursor); a lone mod starts open (collapsing the only group helps nobody).
- **Clicking the heading** (`mods/toggle-mod:<name>`) opens or closes it;
  the page closes any open picker first.
- **Ticking** the mod's box still ticks every ship in it, hidden or not; the
  ticked count includes them.
- Python owns which mods are open (payload `mods[].open`); the page only
  leaves a closed mod's rows out.
- Approaches: by class (variant groups under the default) was sketched and
  set aside: it needs regrouping, a head-row rule for stock or out-of-mod
  defaults, and rows that move between groups while edited. By mod reuses
  the heading rows that exist. Class collapsing inside an open mod can come
  later if big packs need it. (Mark chose by mod.)

## Decided by Mark

- Approach A; the footer and Save-and-Play behaviour as sketched above.
- Every field editable on first import stays editable.

## Builder's calls (stated, approved with the design)

- A written file holds all of the ship's details, not only the changed field
  (if the mod author later changes another field, the player's file still
  wins).

## Left to the builder

- How "changed" is tracked internally (snapshot of the opening answers is the
  obvious way).
- Exact intro wording.

## Tests

`tests/unit/test_mods_screen_panel.py` (and `test_mods_screen.py` for the
orchestration): home rows editable and tickable; Playable toggle and
ticked-row bulk edit in home mode; only changed ships are written; star move
marks both ships changed; Play vs Save and Play label/outcome; disabled while
invalid; Esc with and without changes; write error surfaced and screen stays
open; Play with no changes writes nothing.
