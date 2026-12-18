# Native App layer Stage 4d (event bus): the dispatch loops in C over Python-owned tables

**Status:** design, 2026-11-15. Programme `docs/superpowers/specs/2026-11-11-native-app-layer-programme-design.md` item 4 (Stage 4 = 4a-4d, Mark 2026-11-15). Branch `ws/native-app-stage4d-events` in worktree `.claude/worktrees/native-app-4d-events`, from the 4b tip `03b275a08`; built in parallel with the main line (Mark: "anything we can do to parallelise"), rebased onto the 4c/4d main line when that lands. Recon: `.superpowers/sdd/2026-11-15-native-app-stage4d-event-bus/recon/report.md` ("recon"). Like-for-like: no approval round; Mark: run through 4d without waiting.

## 1. Why
Every SDK event goes through `engine/appc/events.py`: about 2.5 events a tick at 64 ships, but each walks long handler lists in Python. The measured machinery cost is about 0.85% of the main thread at 128 ships (≈ 0.14 ms a frame; recon "Cost"): the broadcast scan (one filtered `ET_WEAPON_HIT` entry per AI ship, about 65 filter compares per hit), the linear Python `RemoveBroadcastHandler`, registration churn, and the instance chain (`CallNextHandler`: 20 SDK calls a tick, all no-ops on wrappers). The handler bodies are SDK Python and stay. The bus remains a GIL-serial phase; this is cost, not threading.

## 2. Scope
1. **A frozen oracle and a differential first.** `tests/helpers/event_bus_oracle.py`: the replaced Python bodies verbatim (events.py's `_resolve_handler` through `dispatch_passes`, bound to `events`' globals), used only by tests. A seeded fuzz differential drives oracle and C with re-entrant handlers (register/remove mid-dispatch, `SetDestination`, nested `AddEvent` and `ProcessEvent` on another object, raising handlers, freed owners and filters + `gc.collect`, id reuse, non-int stub keys) and compares the call log (handler, receiver, event identity, type, destination at call time, exception), the tables, `_chain_passed` and `_freed_*` after each `AddEvent`. It also pins semantics no test guards today (recon "Consequences" + per-entry destination re-read, the wrapper's live-list walk, `_TopWindow` skip, `getattr` suppressing only AttributeError, recursion depth parity).
2. **The instance chain in C:** `TGEventHandlerObject.ProcessEvent` / `_invoke_next_handler` / `CallNextHandler` for the stock class; `TGPythonInstanceWrapper.ProcessEvent` / `CallNextHandler`. Frames, LIFO order, skip of unresolvable names, `_chain_passed`, exceptions propagating, `Py_EnterRecursiveCall` per hop.
3. **`AddEvent` / `_dispatch` in C** over Python snapshots: the sweep, the generic `dest.ProcessEvent` call (overrides are called, never inlined), func then method broadcasts oldest first, the filter rule, prune-once, `GetPyWrapper` inline when the wrapper class's is stock, failures through `_log_broadcast_failure` (output unchanged), `_release_id` in `finally`.
4. **Registration in C:** `AddBroadcastPythonFuncHandler`, `AddBroadcastPythonMethodHandler` (the dedupe index and prune rule unchanged), `RemoveBroadcastHandler` (a C scan; identity + `==` on the name exactly as today), the freed-owner sweep and drop.
5. **The tables move into C++** (R1): public calls for every engine site and test that touched them.
6. **Docs**: CLAUDE.md row, programme item 4 status, this spec's Outcome.

## 3. Rulings (ours, recorded)
- **R1 C++ owns the handler tables** (Mark, 2026-11-15: the direct reaching-in is a migration hangover, not a design we would choose). The tables (`_broadcast_handlers`, `_method_handlers` with its dedupe index, instance `_handlers`, `_dispatch_stack`) move into `event_bus.cc`, holding owned references to the handler names/wrappers/filters (filters weakly, as today). Engine code stops touching them and uses public calls instead: clear all (mission swap, `reset_mission_state`, harness), filter/drop by owner or predicate (mission_change.py:292-302, ai_teardown.py:89-101, station_hostility.py:73), insert the warp engine step (warp_button.py:33), read-only listing (bridge_officers.py:108, host_loop.py:2275). Tests use the same calls plus one reset helper; the 26 structural tests are rewritten against public calls. Ordering, snapshot, dedupe and prune semantics are unchanged (the differential proves it). Built after the loops (Task 5), so each step stays provable.
- **R2 Like-for-like fidelity:** broadcasts stay flat, `AddEvent` stays synchronous, snapshots as today (a handler removed mid-dispatch still runs; one added mid-dispatch does not see the current event). Whether BC chains broadcasts or queues events is outside 4d.
- **R3 No destination index.** In C the per-entry scan is a weakref deref and an identity compare, so an index buys little and the mid-dispatch `SetDestination` (SDK BridgeHandlers.py:194-211) makes one fragile. Exactness rule for the re-read: when the event's `GetDestination` resolves (per type version) to the 4a C slot getter, the C walk reads `_destination` after every step that can run Python (each handler call, each `ProcessEvent`, each weakref deref that can trigger a callback); otherwise it calls `GetDestination()` per entry exactly as the body does.
- **R4 Late binding kept:** string handlers are resolved at every dispatch in C (`sys.modules` lookup + `getattr`), never cached (mods and our guards rebind module attributes).
- **R5 No gate for patched bus internals** (programme §3.2, SIG-235): tests that monkeypatch `events._resolve_handler` or count `_handler_dead` calls are rewritten to the new rule; `_SWEEP_SMALL` and `_PRUNE_FLOOR` are read from the module dict at use (one tests monkeypatches `_SWEEP_SMALL`; reading at use keeps it working and costs one dict lookup per sweep).
- **R6 Public behaviour of the Python bodies is the spec**; their bodies are deleted once the C path is in, the oracle keeps them.
- **R7** No perf capture in this stream (launches wait for the post-4d gate; Mark measures Stages 3+4 as a whole).
- **R8** C code lives in `native/src/host/event_bus.{h,cc}`, built with the same fp flags as `method_getters.cc`, installed through the 4a/4b descriptor mechanism (`c_getters` / `install_fixed_getter`) where the method is on an engine class.

## 4. Tests
The differential (§2.1) is the authority. Focused existing files per task (recon "Tests"). `tests/integration/test_native_ai_ab.py` and `tests/integration/test_golden_fights.py` expectations never move (BLOCKED if they would). Never `tests/host`, a whole suite, or a gate.

## 5. Exit
All five parts in C (tables C++-owned); the differential green over ≥ 10,000 seeded sequences plus the stock scenes; replaced bodies deleted; no golden or A/B expectation moved. Measurement after the post-4d full gate (Mark's ruling).

## 6. Outcome (2026-11-16)
Built on `ws/native-app-stage4d-events`; not merged, not live-checked.

**Commits** (ledger): `7dc702f63` oracle + fuzz differential; `afa33106c` differential reaches populated dispatch and every branch; `7d24ea8e2` deep chains run in a child interpreter; `8b98903ed` instance chain in C; `4efbc3d11` `AddEvent`/dispatch in C; `b1344ca76` registration in C; `65c19408c` C++ owns the tables.

**Deviations and rulings.**
- The freed-owner sweep and drop moved from Task 4 to Task 3 (they belong to the dispatch walk).
- Five module helpers left callerless were deleted from `events.py` (the oracle keeps them).
- Tables live in C++ behind a per-object opaque `_event_tables` handle (class default None, GC-visible through `__dict__`); public calls: `RemoveAllBroadcastHandlers`, `RemoveBroadcastHandlersIf`, `AddOldestPythonFuncHandlerForInstance`, `Get*Handlers`. The oracle runs on its own private Python tables.
- Four engine readers beyond the R1 list were converted (nebula_runtime, dash_helm, weapon_tactical_commands, input.py), plus about 100 test files; two `tests/host` files were converted but not run (no launches): they run in the post-4d full gate.
- The gameloop harness clears only the func table (as before).
- An escaping error links a synthetic traceback frame (`events.py`, line 0, `_dispatch`) so locals live as long as under Python. Two known differences (documented in `event_bus.h`): `frame.clear()` does not release them, and the logged traceback lacks the `_dispatch` frame lines.
- ~1.6 KiB of C stack per `CallNextHandler` hop; `RecursionError` on main, 1 MiB and 16 MiB threads, a crash on 512 KiB threads; real SDK chains are under 20 hops.
- `ProcessEvent` no longer accepts the event as a keyword.
- `_request_alert` (`engine/host_loop.py`): if the XO's `GetMenu()` ever answered a stub, the old read of the menu's handler table answered a truthy stub and the event was posted; `instance_handlers` answers `[]`, so the level is now set directly. Benign, and effectively unreachable since the Stage 4d stubs stream (`CharacterClass.GetMenu` is real; no catch-all is left).

**Measurements.** None in-game (R7). The differential passed 10,000 seeds; mutation checks (C mutants) were all caught; the 20k-round leak probe was flat; A/B and golden expectations did not move. No perf number exists yet.

**Follow-ups.** BC's `RemoveAllBroadcastHandlersForObject` is not implemented (two SDK callers, multiplayer only: `Multiplayer/MissionMenusShared.py:268,277`; already a stub before this stream; `RemoveBroadcastHandlersIf` could back it; check the stub heatmap after the gate). Windows 1 MiB main-thread stack depth is unmeasured. The 3.12+ code paths are not compiled here. Minor review items deferred to the final wave (TypeError qualname text, `GetBroadcastMethodIndex` is test-only on a production class, a double clear in test_set_transition_events).
