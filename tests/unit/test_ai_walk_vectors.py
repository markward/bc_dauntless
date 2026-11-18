"""The AI walk vectors of the walk differential's scenes (native App layer
Stage 7c Task 1; spec
docs/superpowers/specs/2026-11-18-native-app-stage7c-control-ai-fields-design.md
§10).

Every scene of ``tests/unit/test_ai_walk_differential.py`` that the walker
oracle compared, minus the two launch cases (``test_ai_walk_vectors_launch.py``)
and the ``test_harness_catches_*`` tests (their intents are
``test_ai_walk_vectors_catch.py``), run natively and held to its recorded
vector (``tests/fixtures/ai_walk_vectors/test_ai_walk_vectors/``): the call
log and the snapshot, tick for tick, and the native-entry invariants. Each
test's own assertions on the scene still run on the native record.

The tests are the differential's own functions, re-exported here with
``run_walk_diff`` routed to ``ai_walk_vectors.check`` (until the oracle is
retired and the bodies move here). A moved vector is BLOCKED unless Mark
rules it a behaviour change (spec §10.1).
"""
import pytest

from tests.helpers import ai_walk_diff as awd
from tests.helpers import ai_walk_vectors as awv
from tests.unit import test_ai_walk_differential as _source


#: The differential tests replayed here, registered by name (a test
#: that walks a scene through ``run_walk_diff`` and expects it to
#: agree). A recorded vector whose test is not listed fails
#: tests/tools/test_ai_walk_vectors_complete.py.
REPLAYED = (
    "test_a_condition_activate_that_raises_is_swallowed",
    "test_a_finaliser_dropped_mid_walk_runs_where_python_runs_it",
    "test_a_got_focus_latched_before_the_flush_is_skipped",
    "test_a_member_reclassified_mid_set_is_tested_when_reached",
    "test_a_nested_root_walk_from_the_root_end",
    "test_a_patched_driver_function_is_called_by_both_walkers",
    "test_a_script_editing_the_list_mid_loop_is_seen_as_python_sees_it",
    "test_add_ai_on_a_priority_list_being_scanned",
    "test_an_injected_node_type_is_honoured",
    "test_builder_ai_whose_builder_create_raises",
    "test_conditional_a_non_memoisable_evalfunc",
    "test_conditional_an_evalfunc_that_raises",
    "test_conditional_locals_are_released_where_python_releases_them",
    "test_conditional_status_written_directly_by_a_test",
    "test_engine_glue_raising_escapes_the_walk",
    "test_every_stock_handler_runs_natively",
    "test_exceptions_escaping_the_walk_and_swallowed_ones",
    "test_nested_root_walk_from_focus_and_update_hooks",
    "test_preprocessor_resets_its_contained_ai",
    "test_priority_child_rollback_and_the_priority_rules",
    "test_ps_status_mapping_in_both_arms",
    "test_r7_a_nested_walk_over_the_same_list_while_diverged",
    "test_r7_a_rebind_drops_the_last_reference_to_a_member",
    "test_r7_edits_just_before_all_done",
    "test_r7_random_add_ai_mid_draw",
    "test_r7_remove_ai_by_index_mid_loop",
    "test_r7_remove_ai_by_priority_mid_loop",
    "test_r7_sequence_remove_ai_mid_loop",
    "test_r7_two_rebinds_in_one_loop",
    "test_random_ai_tree_no_sensors_evasive_shape",
    "test_roster_locals_are_released_where_python_releases_them",
    "test_roster_releases_a_cleared_or_replaced_root_where_python_does",
    "test_roster_releases_the_ai_local_at_an_ai_less_ship",
    "test_scheduler_clear_ai_fires_ai_done_once",
    "test_scheduler_defensive_skip_patched_cap_and_int_due_time",
    "test_scheduler_exceptions_escaping_the_roster",
    "test_scheduler_ignores_a_stale_stamp_above_the_upper_bound",
    "test_scheduler_min_keeps_the_noted_due_on_a_tie",
    "test_scheduler_set_ai_on_a_sleeping_ship",
    "test_scheduler_skips_a_ship_while_it_sleeps",
    "test_script_sets_and_clears_the_ai_of_its_own_ship",
    "test_script_update_calls_force_update_on_another_node",
    "test_sequence_ai_skip_dormant_and_loops",
    "test_sequence_takes_n_once_and_reads_its_list_live",
    "test_ship_added_mid_roster_ticked_this_tick",
    "test_skip_active_retains_the_subtree_focus",
    "test_stock_node_activation_tests_with_no_edge_are_counted_natively",
    "test_the_activation_edge_reads_and_writes_like_the_stock_body",
    "test_the_ai_breakdown_path_dispatches_through_timed_dispatch",
    "test_the_non_interruptable_bypass",
    "test_the_out_of_action_slot",
    "test_the_preprocessor_arity_cache_paths",
    "test_the_root_end_runs_its_four_phases_natively_in_order",
    "test_walk_locals_are_released_where_python_releases_them",
)
globals().update({n: getattr(_source, n) for n in REPLAYED})


@pytest.fixture(autouse=True)
def _replay(monkeypatch):
    awv.replay(monkeypatch, awd)
