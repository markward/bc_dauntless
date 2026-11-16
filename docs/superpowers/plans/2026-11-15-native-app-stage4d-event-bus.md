# Native App Stage 4d (event bus) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The event bus's loops (instance chain, dispatch, registration) run in C, and C++ owns the handler tables; behaviour identical to the Python bodies.

**Architecture:** `native/src/host/event_bus.{h,cc}` implements the walks (first over the Python tables, then over C++-owned tables after Task 5), installed as C method descriptors on the engine classes. A frozen oracle of the Python bodies plus a seeded re-entrant fuzz differential is the authority.

**Tech Stack:** C++ (`_dauntless_host`), CPython 3.11 C API (3.12-3.14 must compile and stay exact), Python (`engine/appc/events.py`), pytest, ctest.

**Spec:** `docs/superpowers/specs/2026-11-15-native-app-stage4d-event-bus-design.md`. **Recon:** `.superpowers/sdd/2026-11-15-native-app-stage4d-event-bus/recon/report.md`.

## Global Constraints
- Worktree `/Users/mward/Documents/Projects/bc_dauntless/.claude/worktrees/native-app-4d-events`, branch `ws/native-app-stage4d-events`; never touch another worktree.
- Never launch the game, headless included: no `./build/dauntless`, `tools/golden_ab.py`, headless missions, perf runs, `tests/host`.
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Stage explicit paths; `git commit -F <file>`; messages end `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Temporary mutation: cp backup → mutate → cp restore → diff.
- Build `cmake --build build -j 6 --target dauntless _dauntless_host`; never reconfigure; never bare `-j`.
- Tests: focused files only + tree guards (`tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`); never a whole suite, a gate, an empty file list, `uv run --active`. Don't run Python from the session scratchpad root.
- Exactness: behaviour identical to the oracle (spec §2-3), including exception propagation vs logging, stderr text, snapshot semantics, re-entrancy and recursion depth.
- No gate honouring a patch of an App method or bus internal (spec R5); type-version decisions only.
- `tests/integration/test_native_ai_ab.py` / `test_golden_fights.py` expectations never move (BLOCKED).
- Label constraints SDK-forced / our design / platform.

## Review Focus
1. A handler that calls `pEvent.SetDestination(x)` mid-dispatch: later filtered broadcasts see `x` (SDK BridgeHandlers SetAlertLevel shape).
2. A handler that removes another handler mid-dispatch: the removed one still runs this dispatch (snapshot), unless its owner died.
3. A destination `ProcessEvent` that raises: the exception propagates and no broadcast runs; a broadcast that raises is logged with today's stderr text and the walk continues.
4. Owner/filter freed during the walk (weakref callback mid-scan): no crash; pruning exactly as the oracle.
5. Deep `CallNextHandler` chains: RecursionError at the same depth class as Python, never a C stack overflow.

---

### Task 1: frozen oracle and the differential
**Files:** create `tests/helpers/event_bus_oracle.py`, `tests/helpers/event_bus_diff.py`, `tests/unit/test_event_bus_differential.py`. No engine change.
- [ ] Oracle = events.py bodies `_resolve_handler` … `dispatch_passes` (recon line ranges; re-check) verbatim, bound so it runs on the real classes (swap bound methods in a context manager).
- [ ] Fuzzer: seeded op sequences covering every item in spec §2.1; comparison of call log, tables, `_chain_passed`, `_freed_*`; Review Focus 1-5 as named cases.
- [ ] Today the differential compares oracle vs the current Python (must be green: proves the oracle and harness). Run it + tree guards → commit `test(stage4d-events): frozen event-bus oracle and fuzz differential`.

### Task 2: instance chain in C
**Files:** create `native/src/host/event_bus.{h,cc}` (register in host bindings, CMake with the `method_getters.cc` fp flags); `engine/appc/events.py` (install C `ProcessEvent`/`CallNextHandler` on `TGEventHandlerObject` and `TGPythonInstanceWrapper`; delete the Python bodies incl. `_invoke_next_handler`); oracle covers them.
- [ ] Failing: differential in C mode for chain ops; `test_event_handler_chain`, `test_event_chain_passes`, `test_warp_button_chain`, `test_warp_button_handler_sweep` (rewrite its `_resolve_handler` monkeypatch per R5), `test_ship_alert_event`, `test_raw_keyboard_dispatch`, `test_top_window`; subclass overrides (recon list) still called.
- [ ] Implement; resolution in C uncached (R4); `Py_EnterRecursiveCall` per hop.
- [ ] Build; run those files + differential + tree guards → commit `perf(stage4d-events): the instance handler chain in C`.

### Task 3: `AddEvent` / `_dispatch` in C
**Files:** `event_bus.cc`, `events.py` (delete `_dispatch` body, `AddEvent` body, `dispatch_passes` only if its body becomes a thin call), oracle.
- [ ] Failing: differential in C mode for dispatch ops (all Review Focus items); `test_events`, `test_event_manager_method_handler`, `test_broadcast_handler_filter`, `test_freed_owner_handlers_dropped`, `test_killing_hit_event_order`, `test_weapon_hit_event`, `test_timers*` (grep), `test_radiation*`/`test_nebula*` that use `dispatch_passes`.
- [ ] Implement per spec §2.3 and R3 (destination re-read rule).
- [ ] Build; run those + differential + `tests/integration/test_native_ai_ab.py` + `test_golden_fights.py` + tree guards → commit `perf(stage4d-events): AddEvent dispatch in C`.

### Task 4: registration in C
**Files:** `event_bus.cc`, `events.py` (Add*/Remove/sweep/drop bodies; `_HandlerList` stays a Python list subclass and its `_dedupe` semantics are unchanged), oracle.
- [ ] Failing: differential for registration ops; `test_method_handler_add_constant_time` (rewrite the `_handler_dead` counter per R5 to an observable equivalent), `test_broadcast_method_handler_dedupe`, `test_condition_in_range`, `test_mission_change`, `test_destroyed_objects_are_released`, `test_quickbattle_end_frees_battle`, `test_event_manager_method_handler`.
- [ ] Implement; `_SWEEP_SMALL` / `_PRUNE_FLOOR` read at use (R5).
- [ ] Build; run those + differential (≥ 10,000 seeds once, then the default count) + tree guards → commit `perf(stage4d-events): handler registration in C`.

### Task 5: C++ owns the handler tables
**Files:** `event_bus.{h,cc}` (tables + public calls), `engine/appc/events.py` (the table attributes go; `TGEventManager`/`TGEventHandlerObject`/`TGPythonInstanceWrapper` keep their public API), the engine sites (spec R1 list: mission_change.py, ai_teardown.py, host_loop.py, station_hostility.py, warp_button.py, bridge_officers.py), `tools/mission_harness.py` + `tests/conftest.py` (clear via the reset call), `tests/helpers/event_bus_diff.py` (`tables_view`/`reset_tables` redirected), the 26 structural test files + the ~100 setup `.clear()` sites (grep `_method_handlers|_broadcast_handlers|\._handlers\b` in tests/, not tests/host).
- [ ] Failing: public-call tests (clear all, drop by owner/predicate, insert engine step, listing) matching today's in-place mutations exactly; differential still green through the redirected view.
- [ ] Implement; delete the Python table attributes (no compatibility shim — engine and tests use the calls).
- [ ] Build; run every test file the grep finds, the differential (≥ 10,000 seeds once), `tests/integration/test_native_ai_ab.py`, `test_golden_fights.py`, tree guards → commit `refactor(stage4d-events): C++ owns the event handler tables`.

### Task 6: docs
- [ ] CLAUDE.md row "Native event bus" (tables Python-owned, C walks, late binding, the R3 re-read rule, oracle + differential paths) within the tests/docs budget; programme item 4 status; spec Outcome. Run `tests/docs` → commit `docs(stage4d-events): native event bus`.
