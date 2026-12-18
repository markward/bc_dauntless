# Mods Screen Home Editing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every gate-editable mod-ship detail editable in the Mods screen's home mode, saved on **Save and Play**.

**Architecture:** `ModsScreenPanel` already holds every editing rule for gate mode. Home mode builds all mod ships as editable rows (without suggestion pre-fills), snapshots each row's would-write answers at open, and on Play writes only rows whose answers differ, through the existing writer. The orchestrator passes every mod ship as editable in home mode; the page renders the new footer fields.

**Tech Stack:** Python 3.11 (pytest), CEF page JS (no test harness; checked live).

**Spec:** `docs/superpowers/specs/2026-11-16-mods-screen-home-editing-design.md`

## Global Constraints

- Work in the worktree `.claude/worktrees/mods-home-editing` on branch `feat/mods-home-editing`. Never commit to `main`.
- ⛔ No destructive git (`checkout --`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`/`add .`). Stage explicit paths.
- ⛔ Run only the focused test files named in each task plus the cheap guards (`tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`). Never a whole suite, never a gate script.
- Commits: `git commit -F <file>`, message ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Button labels, exactly: `Play` (no changes), `Save and Play` (≥1 changed ship).
- Status with changes, exactly: `"1 ship changed"` / `"N ships changed"`.
- Home intro, exactly: `"Every ship your installed mods add. Click any detail to change it; your changes are saved into each mod's folder when you press Save and Play."`

## Before you start (worktree setup, once)

From the worktree root: `cp ../../../settings.json .`, `mkdir -p mods && cp -Rc ../../../mods/. mods/`, `uv sync --extra dev`, then
`U=~/.local/share/uv/python/cpython-3.11.15-macos-aarch64-none; cmake -B build -S . -DCMAKE_BUILD_TYPE=Debug -DPython3_EXECUTABLE=$PWD/.venv/bin/python3 -DPython3_ROOT_DIR=$U -DPython3_FIND_FRAMEWORK=NEVER -DPython3_FIND_STRATEGY=LOCATION` and `cmake --build build -j 8` (never bare `-j`). Pass `-DFETCHCONTENT_SOURCE_DIR_<DEP>=<main>/build/_deps/<dep>-src` for CEF, GOOGLETEST, NLOHMANN_JSON, OPENAL_SOFT, PYBIND11 so nothing re-downloads. Check: `uv run pytest tests/unit/test_mods_screen_panel.py -q` passes before any edit.

## Review Focus

1. **Opening the screen and pressing Play with no edits must write nothing.** A row whose record has `sub_menu` but no `variant_of`, or whose author dict omits `class_default`, must not count as changed. (Task 1 test `test_home_play_without_edits_writes_nothing`.)
2. **Editing a value and editing it back counts as no change.** (Task 1 `test_home_edit_and_revert_is_not_a_change`.)
3. **A write error leaves the screen open, edits intact, and Play retryable.** (Task 1 `test_home_write_error_keeps_screen_open_and_edits`.)
4. **Bulk-ticking a whole mod and flipping Playable writes every ticked ship and nothing else.** (Task 1 `test_home_tick_mod_playable_writes_only_that_mod`.)
5. **Moving the class-default star writes both the old and the new default.** (Task 1 `test_home_star_move_writes_both_members`.)

---

### Task 1: Panel — editable home mode, change tracking, Save and Play

**Files:**
- Modify: `engine/ui/mods_screen_panel.py`
- Test: `tests/unit/test_mods_screen_panel.py`

**Interfaces:**
- Produces: `ModsScreenPanel("home", editable, [], ...)` treats every `editable` record as an editable row whose answers are **only** the record's own values (`dict(r.values, variant_of=r.variant_of, class_default=r.class_default)`); `suggest` is not called in home mode.
- Produces payload keys (both modes): `"changed": int`, `"play_label": "Play" | "Save and Play"`, `"can_play": bool` (= `_ready()`).
- Produces outcome `"play"` from `dispatch_event("play")` in home mode only after a successful write (or with no changes).

- [ ] **Step 1: Write the failing tests** (add a helper `home(*records, writer=None)` → `ModsScreenPanel("home", list(records), [], species=SPECIES, stock_classes=STOCK, writer=writer)` and a `done(ship_id, **over)` record factory with all five MANDATORY values present and `missing=()`; replace `test_home_mode_is_read_only_with_play`):

```python
def test_home_rows_are_editable_and_tickable():
    p = home(done("DCMPA"))
    assert row(p, "DCMPA")["editable"] is True
    ev(p, "tick", "DCMPA")
    assert payload(p)["ticked"] == 1

def test_home_play_without_edits_writes_nothing():
    p = home(done("DCMPA", sub_menu="Defiant Class"), done("DCMPB"),
             writer=lambda rows: pytest.fail("must not write"))
    assert payload(p)["changed"] == 0 and payload(p)["play_label"] == "Play"
    ev(p, "play")
    assert p.outcome == "play"

def test_home_playable_edit_saves_only_that_ship():
    written = []
    p = home(done("DCMPA"), done("DCMPB"), writer=lambda rows: written.extend(rows))
    ev(p, "set", "DCMPA", "playable", "0")
    pl = payload(p)
    assert (pl["changed"], pl["play_label"], pl["status"]) == (1, "Save and Play", "1 ship changed")
    ev(p, "play")
    assert p.outcome == "play"
    (w,) = written
    assert w.ship_id == "DCMPA" and w.answers["playable"] is False
    assert set(w.answers) >= {"title", "species", "era", "role", "playable"}

def test_home_edit_and_revert_is_not_a_change():
    p = home(done("DCMPA"))
    ev(p, "set", "DCMPA", "playable", "0")
    ev(p, "set", "DCMPA", "playable", "1")
    assert payload(p)["changed"] == 0

def test_home_tick_mod_playable_writes_only_that_mod():
    written = []
    p = home(done("DCMPA"), done("DCMPB"), done("XA", mod="Other"),
             writer=lambda rows: written.extend(rows))
    ev(p, "tick-mod", "DCMPv2")
    ev(p, "set", "DCMPA", "playable", "0")
    assert payload(p)["status"] == "2 ships changed"
    ev(p, "play")
    assert sorted(w.ship_id for w in written) == ["DCMPA", "DCMPB"]

def test_home_star_move_writes_both_members():
    written = []
    a = done("DCMPA", variant_of="Defiant", class_default=True)
    b = done("DCMPB", variant_of="Defiant")
    p = home(a, b, writer=lambda rows: written.extend(rows))
    ev(p, "star", "DCMPB")
    ev(p, "play")
    by = {w.ship_id: w.answers["class_default"] for w in written}
    assert by == {"DCMPA": False, "DCMPB": True}

def test_home_invalid_row_disables_play():
    p = home(done("DCMPA"), writer=lambda rows: pytest.fail("must not write"))
    ev(p, "set", "DCMPA", "title", "")
    assert payload(p)["can_play"] is False
    ev(p, "play")
    assert p.outcome is None

def test_home_write_error_keeps_screen_open_and_edits():
    calls = []
    def flaky(rows):
        calls.append(rows)
        if len(calls) == 1:
            raise GateWriteError("/mods/x/zz_Dauntless_DCMPA.py: Permission denied")
    p = home(done("DCMPA"), writer=flaky)
    ev(p, "set", "DCMPA", "playable", "0")
    ev(p, "play")
    assert p.outcome is None and "Permission denied" in payload(p)["error"]
    assert row(p, "DCMPA")["playable"] is False
    ev(p, "play")
    assert p.outcome == "play"

def test_home_esc_plays_without_changes_and_is_ignored_with_them():
    p = home(done("DCMPA"))
    p.handle_key_esc()
    assert p.outcome == "play"
    p = home(done("DCMPA"), writer=lambda rows: pytest.fail("must not write"))
    ev(p, "set", "DCMPA", "playable", "0")
    p.handle_key_esc()
    assert p.outcome is None and row(p, "DCMPA")["playable"] is False

def test_home_intro_and_gate_payload_keys():
    assert payload(home(done("DCMPA")))["intro"] == (
        "Every ship your installed mods add. Click any detail to change it; your changes "
        "are saved into each mod's folder when you press Save and Play.")
    assert payload(gate(rec("DCMPA")))["play_label"] == "Play"
```

`done(ship_id, **over)` passes `mod`, `sub_menu`, `variant_of`, `class_default` through to `rec()` and fills `values` with `{"title": ship_id[4:] or ship_id, "era": ("DS9", "DS9"), "role": "tactical", "species": "Federation", "playable": True}`.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/unit/test_mods_screen_panel.py -q`
Expected: the new `test_home_*` tests FAIL (rows not editable / missing payload keys); all existing gate tests PASS.

- [ ] **Step 3: Implement in `engine/ui/mods_screen_panel.py`**

- `__init__`: in home mode, build each `editable` record's answers from the record alone (no `suggest`). After rows exist, store `self._opening: dict[str, dict] = self._write_answers_all()`.
- Extract from `_on_continue` a method `_write_answers(self, r: _Row, flags: dict) -> dict` (the existing MANDATORY + `variant_of`/`class_default` rules, unchanged) and `_write_answers_all(self) -> dict[str, dict]` (file → answers, editable rows only, one `_default_flags()` call). `_on_continue` uses them; its behaviour is unchanged.
- `_changed(self) -> list[_Row]`: editable rows whose `_write_answers_all()[file] != self._opening[file]`.
- `_on_play`: home only. Clear the error; if not `_ready()`, return. If no changes, outcome `"play"`. Else write `WriteRow`s for the changed rows only through `self._writer`; on `GateWriteError` set `self._error` and return; on success outcome `"play"`.
- `handle_key_esc`: home only; no effect if `_changed()`, else outcome `"play"`.
- `_INTROS["home"]`: the exact string in Global Constraints.
- `_snapshot`: add `changed`, `play_label`, `can_play`; in home mode with ≥1 change and no incomplete rows, `status` is `"1 ship changed"` / `"N ships changed"`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/unit/test_mods_screen_panel.py tests/unit/test_mods_screen_blocked.py -q`
Expected: all PASS.

- [ ] **Step 5: Commit** `engine/ui/mods_screen_panel.py tests/unit/test_mods_screen_panel.py` — `feat(mods-screen): home mode edits ship details, saved on Save and Play`.

---

### Task 2: Orchestrator passes every mod ship as editable; page footer; docs

**Files:**
- Modify: `engine/ui/mods_screen.py:39-49` (`_build_panel`)
- Modify: `native/assets/ui-cef/js/mods_screen.js:122-128` (footer)
- Modify: `docs/superpowers/specs/2026-10-01-mod-ships-screen-design.md` (one "Amended by 2026-11-16-mods-screen-home-editing" note under D10 and the not-in-scope line)
- Modify: `CLAUDE.md` Ship metadata catalog row: "a READ-ONLY home mode" → "an editable home mode (Save and Play writes changed ships; spec 2026-11-16-mods-screen-home-editing)"
- Test: `tests/unit/test_mods_screen_orchestration.py`

**Interfaces:**
- Consumes: Task 1's home-mode constructor contract and payload keys `play_label`, `can_play`.

- [ ] **Step 1: Write the failing test**

```python
def test_build_panel_home_makes_every_mod_ship_editable(monkeypatch):
    mod_recs = [object(), object()]
    monkeypatch.setattr(mods_screen.ship_catalog, "incomplete_ships", lambda: [])
    monkeypatch.setattr(mods_screen.ship_catalog, "ships",
                        lambda source: mod_recs if source == "mod" else [])
    monkeypatch.setattr(mods_screen.ship_catalog, "species", lambda: [])
    captured = {}
    # same _FakePanelCls pattern as test_build_panel_passes_stock_classes_dict,
    # capturing editable and readonly
    ...
    mods_screen._build_panel("home")
    assert captured["editable"] == mod_recs and captured["readonly"] == []
```

Also assert `_build_panel("gate")` is unchanged: incomplete ships editable, the rest read-only.

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/unit/test_mods_screen_orchestration.py -q`
Expected: the new test FAILS (home passes ships as read-only).

- [ ] **Step 3: Implement** — `_build_panel`: in home mode `editable = ship_catalog.ships("mod")`, `readonly = []`; gate mode unchanged. In the page footer, the home button reads `p.play_label` and carries ` disabled` when `!p.can_play` (same pattern as Continue). Make the spec note and the CLAUDE.md row edit.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/unit/test_mods_screen_orchestration.py tests/unit/test_mods_screen_panel.py tests/docs -q`
Expected: all PASS.

- [ ] **Step 5: Commit** the five files — `feat(mods-screen): home mode builds every mod ship editable`.

- [ ] **Step 6: Hand Mark the live check** (do not launch): `cd <worktree> && ./build/dauntless --mods` — flip Playable on one ship, see **Save and Play** and "1 ship changed", press it, then confirm in Quick Battle; relaunch with `--mods` and confirm the value stuck.
