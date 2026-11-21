# Fix wave report
1. Double count: engine/appc/sensor_detection.py effective_sensor_range, concealment_at, is_hidden_by_cloak, jammed now return the _py_ answer inside the ValueError branch, so python_rowless counts only when the handle/pair is None. RED: two new tests in tests/unit/test_sensor_rowless_counter.py (jammed, effective range) failed "assert 1 == 0" (python_rowless was 1); GREEN after fix.
2. counts() docstring + frame-profiler.md sensor queries paragraph document public-call (nested) counting; "The standalone" capitalised.
3. hull_bounds.py (module docstring, ~:27, ~:389, _cache docstring), host_loop.py:6431, renderer.py:1277: collision only.
4. Stale refs updated: proximity-membership-map.md:142, radius-scale-audit.md:383, beam_block.h:51 (comment), test_native_interp_twin.py:3-4, test_stage4c_collidables_roster.py:4, test_set_index.py:1128, in_flight.py:83.
5. test_stage4c_collidables_roster.py: hasattr line dropped, test renamed test_the_tick_begins_from_the_roster_members.
6. test_engine_imports_no_oracles.py covers root *.py (App, Foundation, strop, LoadDamageHitSounds); unparsable file now fails. Passes on tree.
Tests: uv run pytest <sensor/can_detect/occlusion/probes/step_answers, stage4c roster, set_index, interp twin, no_oracles, frame_profiler(+spikes), tests/docs, path_indirection, install_write_guard> -> 311 passed.
