# Native App layer Stage 4c (fixes): type version tags on every Python, and ships freed without a reset

**Status:** design, 2026-11-15. Programme item 4 (Stage 4 = 4a-4d). Branch `ws/native-app-stage4c-fixes`, worktree `.claude/worktrees/native-app-4c-fixes`, from the 4b tip `03b275a08`; a parallel stream (Mark: parallelise), rebased onto the main line before the 4c rosters land. Recon: `.superpowers/sdd/2026-11-15-native-app-stage4c-fixes/recon/report.md` (§C, §D, §E). Mark asked for both fixes (2026-11-15): "future-proof this for later versions of python too"; "fix it as you think is most sensible without undermining the test value". Like-for-like: no approval round.

## 1. Fix 1: one version-tag helper that works on 3.11 through 3.14+
`k0_type_tag` (host_bindings.cc ~5439) returns a type's version tag only when `Py_TPFLAGS_VALID_VERSION_TAG` is set; CPython 3.13+ no longer sets that flag ("Unused. Legacy flag" in 3.14), so every cache keyed on it misses on the Linux source builds that use the system Python (exact, slower). The proxnear `fast_radius` decision tests the flag inline too; `method_getters.cc`'s `valid_tag()` already handles 3.12+.

- One helper, `dauntless::type_tag(PyTypeObject*) -> unsigned`, in `native/src/host/instance_dict.h` (home of the version-aware helpers) [ours]:
  - 3.12+: if `tp_version_tag == 0`, `PyUnstable_Type_AssignVersionTag(t)`; return `tp_version_tag` (0 = "no valid tag").
  - 3.11: today's flag test plus the `_PyType_Lookup` assignment.
  - A once-per-process runtime self-probe (a fresh heap class gets a nonzero tag; `setattr` on the class and on its base each move the tag). If it fails, the helper returns 0 for the rest of the process: exact, slower. This covers a future CPython that changes the rules again [platform].
- Every tag reader uses it: `k0_type_tag`'s body, the proxnear inline flag test, `method_getters.cc`'s `valid_tag`, and any other `tp_version_tag` / `VALID_VERSION_TAG` reader in `native/src/host` at the time of the change (re-grep; 4b Task 7 deletes the `readers` namespace's tag use).
- Limits accepted [platform]: the per-class tag budget on 3.13+ (a class modified about 1000 times stops getting tags; caches miss, still exact); no tags for custom-MRO types; free-threaded builds stay excluded.
- Verification: this checkout builds only against 3.11 (the canonical build). 3.12+ is covered by compile-time reasoning, the runtime probe, and a unit test that exercises the probe's failure path. Packaged Linux builds use 3.11 (README); the 3.13+ case is the Fedora/system-Python source build.

## 2. Fix 2: native combat no longer keeps ships alive until `nc.reset()`
3c found that, in the harness, ships built by a scene stay alive until `native_combat.reset()`; a gc referrer walk found no Python root (a C++-held reference or a cache). The 3c motion differential works around it (`_free_last_scene`: `nc.reset`, `ship_lifecycle.reset`, `ids._registry.clear`, `gc.collect`, `nc.configure`, `nc.drain`). The game path is shown freeing battle ships (`tests/integration/test_quickbattle_end_frees_battle.py`). Leading suspects: the iids pins (`_k2_iids_cache`, `_k2_iids_sent`, `_k3_iids_sent`, `_beam_iids_sent`: each pins a `TrackedInstances` keyed by ships), `_k3_rows`, `_step`, and C++ statics (`si::Host::order` owned sets) (recon §D).

- **Test value first** [ours]: a RED test, `tests/unit/test_native_combat_frees_ships.py`, builds and steps a scene the way the 3c motion differential does, drops it, runs `nc.drain()` + `gc.collect()`, and asserts the ships' weakrefs are dead without `nc.reset()`.
- **Find the holder, fix the holder** — never a blanket lifetime rule. Rows already die with their object (finalizer → pending free → drain); adding releases on `ET_OBJECT_DESTROYED` / `DeleteObjectFromSet` would change what tests read about dead-but-referenced ships and is out of scope. Method: refcount-gap bisect (`getrefcount - 1 - len(gc.get_referrers)` > 0 = a non-gc holder), clearing candidates one at a time.
- Then the 3c workaround in `_free_last_scene` is removed and replaced by assertions that the scene's ships are freed: the workaround becomes a test.

## 3. The 4a test-order failure
`tests/unit/test_stage4a_getter_differential.py::test_stock_scene_objects_agree[motion_branches]` fails when `test_native_motion_driver.py` or `test_native_k3_differential.py` ran first in the same process: an `engine.appc.ai` object from their `combat_stress` scenes is still reachable after two `nc.reset()`s, `reset_mission_state` and `combat_clear` — so probably not Fix 2's holder (recon §E).
- Find the root (referrer BFS from a surviving AI node after the motion-driver test). If it is a real leak in game code (state that survives `reset_mission_state` on a mission swap), fix it in `reset_mission_state` (both the swap and the per-test reset call it). If it is test-only state, fix it in the test helpers.
- Then make the 4a test hermetic as well: exclude instances that existed before its scene (held in a list so no `id()` is reused), so one stray object elsewhere can't fail it — but only after the root is fixed, with a regression test that reproduces the order failure in one process.

## 4. Exit
The probe and helper in; every tag reader on it; Fix 2's RED test green without `nc.reset`; the 3c workaround replaced by assertions; the order failure's root fixed with a regression test; no golden or A/B expectation moved. Mark is told what the leak was (programme rule: a found gap is reported).
