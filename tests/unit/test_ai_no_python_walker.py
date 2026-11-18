"""The Python AI tree walker is gone from the engine (phase 6 AI part 4,
Task 8).

Mark's rule (2026-11-07): ported code keeps no permanent Python copy in the
engine. The walker lives in native/src/host/aitree.cc; the Python statement-
for-statement reference it was proven against is a frozen TEST ORACLE
(tests/helpers/ai_walker_oracle.py until Stage 7c Task 4 retired it; the
walk is held to recorded vectors since). What remains in ai_driver under the old
walker names are one-statement forwarders into the native binding, kept only
where a Python caller outside the walk uses the name (native App layer Stage
5a Task 6a, spec §2 item 6): the walk itself runs their bodies with no
module-global lookup, so they are entry points, not patch points (spec R1,
R8 class i), and the forwarders nothing else called are gone.
"""
import ast
import pathlib

from engine.appc import ai_driver

_SRC = pathlib.Path(ai_driver.__file__).read_text()
_TREE = ast.parse(_SRC)

#: Names that were a Python walker body, a forwarder with no Python caller
#: outside the walk, or one of the walk's stock-identity gates (Stage 5a Tasks
#: 6a and 6c), and no longer exist at all.
GONE = (
    "_native_walker", "_tick_ai_python", "_tick_all_ai_python",
    "_tick_all_ai_native", "_refresh_conditional_status_python",
    "_eval_conditional_python", "_condition_statuses_python",
    "_any_condition_python",
    "_dispatch_ai", "_dispatch_priority_child", "_queue_got_focus",
    "_focus_instance_of", "_retain_subtree_focus", "_reconcile_focus",
    "_flush_pending_got_focus", "_reconcile_active", "_condition_statuses",
    "_any_condition", "_stock", "_STOCK_WALK", "_STOCK_HANDLERS",
    "_aitree_condition_statuses", "_aitree_any_condition",
    # The walk state is one C record (Stage 5a Task 6b), and its release is
    # the roster's return / aitree_release_walk_state.
    "_focus_depth", "_ooa_cache", "_reached_this_tick",
    "_reached_this_tick_all", "_reached_this_tick_all_ids",
    "_pending_got_focus", "release_root_scratch",
    # The GetStatus and SetActive / SetInactive gates (Stage 5a Task 6c):
    # the walk reads a TGCondition's `_status` and runs an
    # ArtificialIntelligence's activation edge natively.
    "_STOCK_CONDITION_GETSTATUS", "_STOCK_SET_ACTIVE", "_STOCK_SET_INACTIVE",
    "_stock_get_status_shape", "_stock_set_active_shape",
    "_stock_set_inactive_shape", "_same_body", "_capture_stock",
    "_capture_stock_get_status",
)

#: Names that stay (Python entry points into the native walk, with a Python
#: caller outside it) and may only forward to the native binding.
FORWARDERS = (
    "tick_all_ai", "tick_ai", "_tick_plain",
    "_tick_priority_list", "_tick_sequence", "_tick_random",
    "_tick_conditional", "_tick_preprocessing", "_tick_builder",
    "_dispatch_lost_focus", "_refresh_conditional_status",
    "_eval_conditional",
)


def _defs():
    return {n.name: n for n in _TREE.body if isinstance(n, ast.FunctionDef)}


def test_no_python_tree_walker_remains():
    defs = _defs()
    for name in GONE:
        assert name not in defs, name + " is still defined"
        assert not hasattr(ai_driver, name), name + " is still an attribute"


def test_the_deleted_bindings_are_gone():
    """The two S2 bindings only the deleted forwarders called."""
    import _dauntless_host
    for name in ("aitree_condition_statuses", "aitree_any_condition"):
        assert not hasattr(_dauntless_host, name), name
    assert hasattr(_dauntless_host, "aitree_kind_cache_clear")
    for name in ("aitree_focus_depth", "aitree_release_walk_state"):
        assert hasattr(_dauntless_host, name), name


def test_the_walker_names_only_forward_to_native():
    defs = _defs()
    for name in FORWARDERS:
        assert name in defs, name + " must keep its name (a Python caller)"
        body = [s for s in defs[name].body
                if not (isinstance(s, ast.Expr)
                        and isinstance(s.value, ast.Constant))]
        assert len(body) == 1, "%s has %d statements" % (name, len(body))
        calls = [c.func.id for c in ast.walk(body[0])
                 if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)]
        assert calls and all(c.startswith("_aitree_") for c in calls), (
            "%s calls %r, not a native binding" % (name, calls))


def test_the_native_gate_names_survive():
    for name in ("_DISPATCH_BY_TYPE", "_resolve_dispatch", "_run_script_step",
                 "_report_script_error",
                 "_activate_builder", "_ensure_select_target_initialized",
                 "_sync_fire_script_target_subsystem", "fire_ai_done",
                 "_dispatch_lost_focus",
                 "_memoisable_evalfunc", "_MEMO_KEY_TYPES",
                 "AI_MAX_SLEEP_TICKS", "_TICK_SECONDS", "_AI_BREAKDOWN",
                 "_timed_dispatch",
                 "_note_due", "_note_due_ret"):
        assert hasattr(ai_driver, name), name
