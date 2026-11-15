# Native App Stage 4d (stubs) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** BC's own App surface becomes explicit generated stubs, and the catch-all `__getattr__` on TGObject (and CharacterClass, SetClass, three App.py singletons) is removed, so CPython specialises App method calls.

**Architecture:** A generator turns the committed `stbc.exe` method measurements into a per-class surface table; an installer on `TGObject.__init_subclass__` adds a marked stub for each unimplemented BC name; an audit finds every site that leaned on the catch-all before it goes.

**Tech Stack:** Python 3.11 (engine), pytest; no C++ expected.

**Spec:** `docs/superpowers/specs/2026-11-15-native-app-stage4d-stubs-design.md`. **Recon:** `.superpowers/sdd/2026-11-15-native-app-stage4d-stubs/recon/report.md`.

## Global Constraints
- Worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/native-app-4d-stub`, branch `ws/native-app-stage4d-stub`; never touch another worktree.
- Never launch the game, headless included (no `./build/dauntless`, `tools/golden_ab.py`, headless binary missions, perf runs, `tests/host`). In-process pytest harness missions are allowed as focused files.
- The game never reads the SDK (`tests/unit/test_game_never_reads_sdk.py`): the generator reads only `tools/probes/results/`.
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Explicit paths; `git commit -F <file>`; messages end `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Temporary mutation by cp/restore/diff.
- Build only if C++ changes: `cmake --build build -j 6 --target dauntless _dauntless_host`; never reconfigure; never bare `-j`.
- Focused test files only + tree guards (`tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`); never a whole suite, a gate, an empty file list, `uv run --active`. Don't run Python from the session scratchpad root.
- No golden or A/B expectation moves (BLOCKED). Never baseline or skip a failing test. Never hand-edit the generated table.
- Label constraints SDK-forced / our design / platform.

## Review Focus
1. A stub installed on a base later shadowing a real method added on a subclass or by a module-level assignment (verify catches it).
2. `implements()` vacuously True because a stub is not recognised.
3. An SDK handler calling `pEvent.GetObjPtr()` on an event our emitter built as a plain TGEvent.
4. A `hasattr` guard on a planet/rock/torpedo receiver flipping from True to False and changing UI or combat.
5. `TGAction.__init_subclass__` and the installer both running, in either definition order.

---

### Task 1: generator, table, drift test
**Files:** create `tools/gen_app_surface.py`, `engine/appc/app_surface_generated.py` (generated), `tests/unit/test_app_surface_generated.py`.
- [ ] Failing test: regeneration byte-identical; 16,741 inherited TGObject-derived non-Ptr rows and 1,693 distinct names (re-derive and pin what the CSV gives; if the counts differ, pin the CSV's and say why); TGObject introduces exactly GetObjType, IsTypeOf, GetObjID, Destroy, Print; ShipClass's surface has GetShields; Planet's lacks IsDead; Ptr classes excluded.
- [ ] Implement (introduced-at = in C's surface and in no direct base's; table = {class: (bases, names)}).
- [ ] Run the test, `tests/unit/test_game_never_reads_sdk.py`, tree guards → commit `feat(stage4d-stubs): BC method surface table generated from stbc.exe`.

### Task 2: class map, installer, stub-aware introspection (catch-all still present)
**Files:** create `engine/core/app_surface.py` (map, installer, verify, the stub factory); modify `engine/core/ids.py` (`__init_subclass__`; `implements` skips marked stubs), `engine/appc/events.py` (the `vars(k)` probe), `App.py` (verify at end of import), classes needing an explicit map or engine-only declaration (recon §3), `engine/core/stub_telemetry.py` (record on call). Tests `tests/unit/test_app_surface_install.py`.
- [ ] Failing tests per spec §4 (minus "non-BC raises", which needs Task 4) + Review Focus 1, 2, 5.
- [ ] Implement per spec §2.2-2.3, R4.
- [ ] Run the new tests, `tests/unit/test_ids.py`, `tests/unit/test_stub_telemetry_wiring.py` (rewrite for R4), `test_actions*.py` (grep `__init_subclass__`), tree guards → commit `feat(stage4d-stubs): explicit BC stubs installed per class`.

### Task 3: the audit and every fix
**Files:** a temporary recorder in the catch-alls (`ids.py`, `characters.py`, `sets.py`, App.py's three) writing would-raise / would-flip rows (owner, name, call site) — removed in Task 4; fixes wherever the audit points (emitters, class map, guard sites per R1, `EXTRA_STUBS` per R5).
- [ ] Run the recorder over: every test file under tests/unit and tests/integration that names a touched module, the in-process SDK-mission integration files (grep tests/integration for the mission harness: `mission_harness|run_mission|headless_mission` that run in-process; never tests/host), `tests/unit/test_ai_sdk_scripts_differential.py`, `tests/unit/test_ai_walk_differential.py`, `tests/integration/test_native_ai_ab.py`. Record the full list (with counts) in the report.
- [ ] For each row: fix per R1/R5 with a focused regression test where the behaviour is observable; list every fix (site, what it did before, what it does now) in the report.
- [ ] Run the touched files' tests + the audit set again (zero rows) + tree guards → commit `fix(stage4d-stubs): every reliance on the catch-all made explicit`.

### Task 4: remove the catch-alls
**Files:** `ids.py` (delete `TGObject.__getattr__` and the recorder), `characters.py` + `sets.py` (generated per-name methods with today's semantics; delete their `__getattr__`), `App.py` (`_TGTypedEvent`, `_UtopiaModule`, `_SystemWrapper`), the recon §4d tests (test_ids.py:38, test_stub_telemetry_wiring.py, test_stage4a_getter_differential.py, test doubles subclassing TGObject).
- [ ] Failing tests: a non-BC name raises AttributeError on TGObject, CharacterClass, SetClass and the three singletons; BC names still stub; `type(obj).__getattr__` absent on all six; a specialisation check (e.g. `dis` with adaptive output or a `sys._getframe`-free timing-free assertion that `type(o).__getattribute__ is object.__getattribute__` and no `__getattr__` on the MRO).
- [ ] Implement; grep tests (not tests/host) for `_Stub`, `__getattr__`, bare `TGObject()` and fix those that relied on the catch-all.
- [ ] Run every file the grep finds, the Task 3 audit set, `tests/integration/test_native_ai_ab.py`, `test_golden_fights.py`, tree guards → commit `perf(stage4d-stubs): TGObject and friends lose the catch-all __getattr__`.

### Task 5: docs
- [ ] CLAUDE.md "Stub heatmap" row (explicit stubs, generated table, AttributeError for non-BC names, telemetry on call), `stub_telemetry.py`/`ids.py` docstrings, the native comments (recon §4: beam_geometry.cc:185, k1_fire_control.cc:80-90, sensor_detect.cc:550 — comments only), programme item 4; spec Outcome with the full reliance list for Mark. Run `tests/docs` → commit `docs(stage4d-stubs): explicit stubs, no catch-all`.
