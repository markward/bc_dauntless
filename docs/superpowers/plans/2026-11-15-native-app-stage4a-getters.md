# Native App Stage 4a: re-measure and C method getters — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Re-measure the App getter surface on the 3e tip, then make the simple App getters C method descriptors (no Python frame), exact by construction.

**Architecture:** A host helper installs `PyDescr_NewMethod` descriptors on engine classes; each slot getter returns `PyObject_GetAttr(self, name)` (instance-dict fast path only where the type has no data descriptor for the name). The one-line Python bodies are deleted; a frozen oracle drives the differential.

**Tech Stack:** C++ (`native/src/host/`, pybind11 module `_dauntless_host`), CPython 3.11 C API, Python engine (`engine/appc`), pytest, ctest.

**Spec:** `docs/superpowers/specs/2026-11-15-native-app-stage4a-getters-design.md`

## Global Constraints

- Never launch the game, headless included, except Task 1 (Mark consented to the census + sampler re-measure only; NOT the SIG-230 frame-time run).
- Banned git: `checkout -- <path>`, `checkout .`, `restore`, `stash`, `clean`, `reset --hard`, `add -A`, `add .`. Stage explicit paths; `git commit -F <file>`; every message ends `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Build `cmake --build build -j 6 --target dauntless _dauntless_host` (+ the combat gtest target when C++ tests change); never reconfigure; never bare `-j`.
- Tests: focused files only plus tree guards (`tests/docs`, `tests/unit/test_path_indirection.py`, `tests/unit/test_install_write_guard.py`, `tests/unit/test_gate_tiers.py`); never a whole suite, a gate script, an empty file list or `uv run --active`; never `tests/host`.
- Appc contract: no switch, no fallback, no per-call gate honouring a Python override (SIG-235).
- A getter's result is exactly `PyObject_GetAttr(self, name)`; no semantic change anywhere.
- Ask before re-recording any golden or A/B expectation (BLOCKED).
- Label constraints SDK-forced / our design / platform.

## Review Focus

1. A subclass that defines its own override of a converted getter (recon §1 list) must still win.
2. A missing attribute must behave as the Python body did (AttributeError, or the class's `__getattr__` stub on TGObject / the App.py event shim).
3. A name backed by a property or data descriptor (Torpedo `_containing_set`) must go through the descriptor.
4. A test assigning `Class.GetX = ...` must still steer every caller, C callers included.
5. Pre-configure mode and objects with no mirror row: 4a getters read Python attributes only, so they must not touch the mirror.

---

### Task 1: re-measure on the 3e tip (controller; a launch)

- [ ] After the full gate finishes, build Release in a separate worktree at the 4a base `b9901da35` (never `build/` here).
- [ ] Run the field census as Stage 0 §5.2 (64 ships exterior) and the Python stack sampler (phase0-runbook §4, 128 ships exterior, switch interval 0.2 ms).
- [ ] Record captures + one signal in `docs/reference/engine/perf-register.md` (perturbed: shares and counts only, no frame-time claim); commit `docs(perf): Stage 4 re-measure on the 3e tip`.

### Task 2: the C method-getter mechanism

**Files:** create `native/src/host/method_getters.{h,cc}` (registered from `host_bindings.cc`), `engine/appc/c_getters.py` (the install table), `tests/unit/test_c_getters.py`.

**Interfaces — Produces:** `_dauntless_host.install_slot_getter(cls, method_name: str, attr_name: str, doc: str) -> None`; `engine.appc.c_getters.install_all()` called once at engine import after the classes exist; `c_getters.INSTALLED` (tuple of `(cls, method_name, attr_name)`).

- [ ] Failing tests: an installed getter on a toy class returns the instance attribute; `type(cls.__dict__[name]).__name__ == "method_descriptor"`; a missing attribute raises the same AttributeError text as `self._x`; a class with `__getattr__` returns its fallback; a property of that name goes through the property; a subclass override wins; `Class.M = lambda self: 7` replaces it and deleting it does not restore (document: re-run `install_all` is test-only); 3.11 managed-dict fast path and a `__slots__`-free class both work.
- [ ] Implement; the fast path reads the instance dict only when the MRO has no data descriptor for `attr_name` (decided at install); else `PyObject_GetAttr`.
- [ ] A microbenchmark test that prints Python body vs descriptor ns per call (no assertion on time).
- [ ] Run the new file, ctest for any new gtest, tree guards → commit `feat(stage4a): C method descriptors for slot getters`.

### Task 3: convert the getters; GetGameTime

**Files:** `engine/core/ids.py`, `engine/appc/{events,objects,ships,ai,timers}.py`, `App.py` (`_TGTypedEvent`, `UtopiaModule.GetGameTime`), `engine/appc/c_getters.py`; oracle `tests/helpers/oracle_slot_getters.py`; tests `tests/unit/test_stage4a_getter_differential.py`.

**Interfaces — Consumes:** Task 2. **Produces:** the spec §2.4 getters as C descriptors; `UtopiaModule.GetGameTime` as a C method looking up `App.g_kTimerManager.get_time` at call time.

- [ ] Failing differential: for each converted getter, over every engine class inheriting it and the objects of the stock scenes the 3c/3d/3e stock-counter files build, `c_result is oracle_result`; plus the review-focus cases 1-4.
- [ ] Delete the Python bodies, add them to the install table (docstrings to the table); `GetGameTime` as specified.
- [ ] grep tests/ for every deleted body name used as `Class.method.__code__` or similar introspection and fix those tests.
- [ ] Run the differential, every test file naming a converted getter that the grep finds patching it (the recon's 19), `tests/integration/test_golden_fights.py`, `tests/integration/test_native_ai_ab.py`, the 3c/3d/3e stock-counter files, ctest `-R combat_`, tree guards → commit `perf(stage4a): the simple App getters are C method descriptors`.

### Task 4: `_dispatch` reads the destination once

**Files:** `engine/appc/events.py` (`_dispatch` ~1063-1107); test in `tests/unit/test_event_dispatch_destination.py`.

- [ ] First prove or refute: does any SDK script or engine handler call `SetDestination` on the event it is handling? (grep SDK via `tools/dev_sdk.py`'s root, and engine/). If yes: stop, keep per-handler reads, record why.
- [ ] Failing test pinning dispatch order and destination filtering unchanged; hoist; run the event-bus tests the grep names (`tests/unit/test_events*.py` and any naming `_dispatch`) → commit `perf(stage4a): dispatch reads an event's destination once`.

### Task 5: docs

- [ ] CLAUDE.md: a row for C method getters (mechanism, the exact-`GetAttr` rule, patchability, where the table lives), within the tests/docs budget; programme spec item 4 status; this spec's status line → commit `docs(stage4a): C method getters`.
