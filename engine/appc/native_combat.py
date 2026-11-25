"""The native combat mirror, kept in sync from Python.

The combat step's sensor query (can_detect) is moving into C++
(native/src/combat/, spec docs/superpowers/specs/2026-10-30-native-combat-step-design.md).
The C++ reads its inputs from a MIRROR: one row per Python object it looks at
(ObjectClass, ShipSubsystem, the subsystem property, SetClass), one Profile
row per system map, and one set of scalar globals (dials, flags, constants).
This module keeps all of it equal to the Python.

A Set row holds the set's ordered ship and nebula lists, pushed from
contact_index's own buckets after every mutation, and its RESOLVED profile
frame (``push_set_frame``): native never sees a set name (CDM §9.15).

How a row holds a field. No Python descriptor holds or pushes one (the
Owned* / NativeField descriptor classes are deleted, C runtime phase 2 Task
20 slice 20-G1): every member is its object's NATIVE RECORD's
(native/src/host/*_native.h), written by its C method -- which checks the
main thread first and refuses off it -- and read from the record. A name a
descriptor once served is no attribute at all: a write to it makes a dead
instance-dict entry nothing reads. A Torpedo gets no row, by design: its
fields live in its row of the torpedo TABLE, kept in ``projectiles._active``
order (the K3 section below; the table's sync and the record are native,
torpedoes_native.h THE REGISTRY).

Rows live exactly as long as their Python object (C runtime phase 2 Task
5): every App object derives ``_dauntless_host.NativeBase``
(native/src/host/native_base.h), whose instance struct carries the row
handle (``_h.handle_of(obj)``; None: no row) and an ObjectClass's transform
slot. ``register`` in ``__init__`` makes the row and binds it
(``combat_row_bind``: the handle and the row object table's entry
together). When the object dies its dealloc records the free in a native
list, running no Python, and the next drain point frees it (``drain``: no
row is freed while a kernel computes). A row's handle finds its object
again through ONE native table for every kind (``row_object`` /
``row_objects``), whose entry is a back-pointer that owns nothing: an
untracked, callback-less weak reference CPython clears (at the object's
death, and in a cyclic collection before any finaliser, so an SDK
``__del__`` looks its peers up as None; ruling T5-1). One weakref object a
row in memory, zero GC cost (``tests/unit/test_native_row_cost_census.py``).
Copying: a pickle round trip of an AI node or condition makes its own row
(their ``__reduce_ex__``, engine/appc/ai.py); ``copy.copy``, ``copy.deepcopy``
and ``pickle`` of any other App object raise TypeError (the base's records
are state a copy cannot carry; tests/unit/test_native_base_lifetime.py).
An object has a row only while its row is pushed (native
App layer Stage 7a, D1; our design): one registered before the first
``configure()`` (``import App`` builds two; platform: configure() cannot
run inside that import) gets none until configure() gives it one, handles
first, then pushes, sets first. So no reader tests whether the mirror is
live, in Python or C++. ``reset()`` (tests) keeps it live; only the
test-only ``_unconfigure()`` goes back to the state before configure().

``configure()`` (``tools/mission_harness.setup_sdk``, before the first
load; ``GameLoop.__init__`` again, idempotent) makes the mirror live and
reads the audit (fire control native only, spec
docs/superpowers/specs/2026-11-03-fire-control-native-only-design.md §4.1):

- The module is REQUIRED (M2, M10): a missing binding (a stale build) or a
  failed ``_self_check()`` raises there, naming what is missing or what
  differed. Once it has run, the mirror is live and every kernel is native:
  fire control (K1, the tractors with it; M9), K0, K2, K3 and its torpedo
  table, K4, native damage, the tick's effect scope and the dispatched
  sensor queries. A native entry called before it raises
  (``_require_live``, Stage 7a; the C entries -- the K1 session, the AI
  walk -- raise the same text, on the same ``_enabled is True`` test):
  nothing makes the mirror live lazily.
- There is no switch (native App layer Stage 3b, spec
  docs/superpowers/specs/2026-11-13-native-app-stage3b-weapons-design.md
  §4.5, Mark's ruling 1): the kernels have no Python copy in the engine
  (their frozen oracles are tests/helpers/oracle_k*.py).
"""
import collections
import functools
import importlib
import math
import os
import random
import sys
import threading
import traceback
import weakref
from types import MappingProxyType as _MappingProxy
from typing import Mapping

# The main thread's ident (OFF THE MAIN THREAD, below). Bound BEFORE the
# engine imports: importing effect_queue imports hit_feedback, whose native
# install is a main-thread door that reads `_MAIN_IDENT` (store_offmain.h
# on_main_thread; checkpoint A sweep A10), so it must exist by then.
_get_ident = threading.get_ident
_MAIN_IDENT = threading.main_thread().ident

from engine.appc import proximity_cache
from engine.appc import effect_queue as _effect_queue
from engine.appc.math import TGPoint3
from engine.appc.transform_store import get_store as _get_store
from engine.core import frame_profiler as _prof
from engine.core import ids as _ids

# A plain import: engine.core.ids (imported above) requires the host
# extension through c_getters, so an ImportError fallback here could never
# run (Stage 4a). The `_h is None` checks below stay: tests set it to None
# to reach configure()'s "did not import" message.
import _dauntless_host as _h

# The mirror is live: configure() found every binding and the self-check
# passed. Every kernel is native exactly then (_require_live).
_enabled = False
# The sensor queries (sensor_detection, sensor_occlusion) the kernel answered
# and the ones it refused are counted in C (native/src/host/sensor_queries.h):
# counts() reads them as "native_calls" / "fallbacks", reset() zeroes them.
# Fire control's no-fires found by this driver, not the kernel (fire control
# native only, R2, R3; k1_no_fire, summed with the kernel's by name, and each
# why logged once: _k1_no_fire): "no_row" (a weapon or system the mirror has
# no row for), "unnamed_target" (a Fire whose target the mirror cannot
# name), "sdk_can_fire" (a CanFire the mirror could not answer) and
# "tractor_row" (a tractor StartFiring or a tractored ship with no row).
_K1_PY_NO_FIRE = ("no_row", "unnamed_target", "sdk_can_fire", "tractor_row")
_k1_no_fire_py = dict.fromkeys(_K1_PY_NO_FIRE, 0)
# K2 (Stage 3b: no whole-step stand-down is left; the kernel refuses what
# it cannot represent, counts()["k2_refusals"]). The drain presents every
# resting contact natively since Stage 9+10 Task E1 (native/src/host/
# k2_present.h; the binding's "k2_present_native", "k2_present_gone",
# "k2_present_unpresentable"): "k2_present_python", the rests a Python batch
# presented, is pinned at 0 (no Python batch is left).
_k2_steps = {"k2_present_python": 0}
# The drain's presentation constants as last sent
# (combat_k2_present_constants: _k2_present_constants()), None unsent.
_k2_present_sent = [None]
# THE ROW OBJECT TABLE (Stage 7e Task 3, spec 2026-11-18-native-app-stage7e-
# row-tokens-design.md §2.2; C runtime phase 2 Task 5; our design): handle ->
# object for every row kind is ONE native table (native/src/host/
# combat_write_apply.h), one untracked, callback-less weak reference a row
# (owns nothing; CPython clears it, before any finaliser in a cyclic
# collection: ruling T5-1), made at registration with the object's handle
# (_register_row: combat_row_bind). It replaced `_registry` (a WeakValueDictionary: a
# KeyedRef a row) and aitree's own row table (AI rows' second weakref). Read
# through row_object(h) / row_objects() here, `_h.combat_row_object` on a
# hot path, its C++ inline natively. A freed row's entry is emptied by the
# drain's combat_unregister; forget_rows empties the table.


def row_object(h):
    """The live object of row `h` (THE ROW OBJECT TABLE), or None: -1 or
    any handle no live row of the table names (never registered, freed,
    forgotten, a stale generation), or a row whose object is gone (before
    the drain frees it too)."""
    return _h.combat_row_object(h)


def row_objects() -> list:
    """[(handle, object)] for every row whose object is alive, in
    registration order (a fresh list: safe to mutate the table under)."""
    return _h.combat_row_objects()


_field_ids: dict = {}
_kind_ids: dict = {}

# system name -> (the map's Profile object, its Profile row handle). One row
# per system map, registered lazily at the first frame push that needs it.
_profiles: dict = {}
# system name -> the sets whose row was last pushed naming that system's
# Profile row (weakly held): the ones re-pushed when the row is replaced.
_profile_sets: dict = {}

# THE HANDLE LAYOUT (mirror.h; C runtime phase 2 Task 5): a non-negative
# handle's kind is `h >> _KIND_SHIFT` (7 bits at 56; bit 63 is the sign).
_KIND_SHIFT = _h.COMBAT_KIND_SHIFT

_push_codes: dict = {}


# ── Required bindings and push codes ─────────────────────────────────────────

#: Every binding a current build has; one missing means the .so is older
#: than this module (a stale build: configure raises, naming it).
_REQUIRED_BINDINGS = (
    "combat_register", "handle_of", "combat_push_scalar", "combat_set_applier",
    "combat_set_floats", "combat_get_scalar",
    # The phase-3 bindings too (the torpedo table, the step scan, K4 and
    # the K3 kernel).
    "combat_torp_add", "combat_step_scan", "combat_step_serial",
    # Stage 3b Task 4: the scan leaves a ship out, counted (its counter
    # binding marks the build).
    "combat_step_counts",
    # The step scan over the tick's Ships roster read (Stage 11+12 Task B2).
    "combat_step_roster", "combat_step_roster_held",
    # The frames table on the Set row (Stage 11+12 Task A3, frames_rows.h).
    "frame_system_id", "combat_set_system_frame", "frame_of_set",
    "frame_offset", "frame_view_set", "frame_view_handle",
    "set_index_member_push",
    # ... and can_detect skips a set member it cannot name, counted.
    "combat_sensor_skip_counts",
    "combat_k4_eligible", "combat_k3_begin", "combat_set_part_poses",
    "combat_k0_begin", "combat_effect_take",
    "combat_apply_hit", "combat_dmg_set_condition",
    # Stage 3d: native SetMaxCondition, and the fast entries' reasons.
    "combat_dmg_set_max_condition",
    "combat_compute_take",
    # K2's ship scan answered from the mirror (phase 6 follow-up 3b): it
    # replaced combat_k2_scan_ships, and its name marks the build.
    "combat_k2_scan_rows",
    # Tractors native (fire control native only, M4).
    "combat_k1_begin_tractor", "combat_tractor_force_step",
    # The native beam render feed (phase 6 follow-up 1, beam_feed).
    "combat_beam_feed", "combat_feed_skip_reasons",
    # The torpedo visual record and the native torpedo render feed (phase 6
    # follow-up 1b, torpedo_feed).
    "combat_torp_set_visual", "combat_torpedo_feed",
    "set_dynamic_lights_budgeted",
    # The torpedo table's owned fields and its reorder (native App layer
    # Stage 3c, Task 2).
    "combat_torp_get_f", "combat_torp_get_v", "combat_torp_reorder",
    # ... and its owned `_mount_key` (Task 3).
    "combat_torp_get_mount",
    # ... and its owned `_target_ship` (Stage 7b Task 5).
    "combat_torp_get_ref",
    # ... and the owned motion points, built as TGPoint3 natively (Task 5).
    "combat_get_point",
    # The native rosters: the motion walk over the set index, its set order
    # (Task 7; combat_motion_step's old explicit-rows form is _rows now).
    "combat_roster", "combat_motion_step_rows", "set_index_set_order",
    "combat_rock_drift_step",
    # The SDK routes and the walk offset (fire control native only, M8).
    "combat_k1_begin_dumb", "combat_k1_begin_fire", "combat_k1_result",
    "combat_k1_can_fire", "combat_k1_walk_manual_offset",
    # The subsystem stage (phase 6 A1): one call per set runs the whole
    # walk, its events queued (native App layer Stage 3a); a .so from
    # before it has the record protocol (combat_subsys_begin / _next)
    # instead, so the stale build is named here rather than the first stage
    # failing on a missing name.
    "combat_subsys_run", "combat_subsys_kinds",
    # Its roster, the native one a set at a time (Stage 3e Task 8).
    "combat_subsys_roster",
    # The native articulation step (Stage 3c Task 12).
    "combat_art_state", "combat_set_rig_unrepresentable",
    "combat_rig_unrepresentable", "combat_rig_leaves",
    "combat_art_refusal_names",
    # The pose state owned by the row (Stage 3c Task 13; the record's
    # members since C runtime phase 2 Task 16).
    "combat_art_poses", "combat_art_transitions", "combat_set_art_poses",
    "combat_set_art_transitions",
    # The skips (Task 8: the four pieces are native only).
    "combat_subsys_skips", "combat_subsys_skip_counts",
    "combat_subsys_skip_counts_reset",
    # Collision-owned state in C++ (native App layer, Stage 1).
    "combat_test_coll_is_warping", "combat_test_coll_offset",
    "combat_coll_get", "combat_coll_set_overlay", "combat_coll_add_overlay",
    "combat_coll_set_on", "combat_coll_set_disabled",
    "combat_coll_forget", "combat_coll_clear", "combat_coll_set_pieces",
    "combat_test_coll_pieces",
    # The contact geometry twins and the debris chunk pose row (Task 4).
    "combat_test_coll_chunk",
    "combat_test_coll_snapshot", "combat_test_coll_world_radius",
    "combat_test_coll_closest_on_ellipsoid", "combat_test_coll_piece_overlap",
    "combat_test_coll_bubble_contact", "combat_test_coll_hull_contact",
    "combat_test_coll_shield_contact", "combat_test_coll_scuff_radius",
    # The collision step (Task 5); its roster read natively and its
    # constants pushed (Stage 11+12 Task C1).
    "combat_coll_begin", "combat_coll_next", "combat_coll_end",
    "combat_coll_roster", "coll_push_constants", "coll_constants",
    # The collision walk's stops, native (Stage 11+12 Task C4,
    # collision_stops.h).
    "collisions_run", "collisions_stop_counts",
    "collisions_reset_stop_counts",
    # The debris chunks, native (Stage 11+12 Task C2, debris_chunks.h).
    "chunk_spawn", "chunks_tick", "chunks_live", "chunks_clear", "chunk_row",
    "chunk_set", "chunks_set_render_observer", "chunks_counts",
    # The sets the step's frames table drops for an unresolved frame (Track
    # A+B fix round 1, ruling AB-3; native_collisions.frame_skips).
    "combat_coll_frame_skips", "combat_coll_reset_frame_skips",
    # The native render feed (native App layer, Stage 2): glow_maps' dark
    # state, items C and D (Task 4), item A (Task 5), item B (Task 6) and
    # item E (Task 7).
    "render_feed_set_dark", "render_feed_set_dark_global",
    "render_feed_clear_dark", "render_feed_cloak",
    "render_feed_running_levels", "render_feed_ships",
    "render_feed_interp_mode", "render_feed_forget",
    "render_feed_ships_cached", "render_feed_glow_register",
    "render_feed_glow_update", "render_feed_glow_cached",
    "render_feed_glow_constants", "render_feed_glow_forget",
    "render_feed_emitters_set", "render_feed_emitters_forget",
    "render_feed_emitters_clear", "render_feed_emitters_cached",
    "render_feed_emitter_lights",
    # The render roster the items iterate (Stage 11+12 Task D1,
    # render_roster.h).
    "render_roster_set", "render_roster_drop", "render_roster_clear",
    "render_roster_rehandle", "render_roster_reset", "render_roster_entries",
    "render_roster_unrowed", "render_roster_force_python",
    "render_roster_note_path", "render_roster_path", "render_roster_counts",
    "render_roster_refusals", "render_roster_reset_counts",
    # The hide mask on the roster's entries (Stage 11+12 Task D2,
    # hide_mask.h), and its readbacks.
    "hide_reasons", "hide_begin_frame", "hide_set", "hide_warp",
    "hide_flush", "hide_last_flush", "hide_hidden_iids", "hide_hidden_for",
    "hide_clear", "cloak_last_push",
    # Owned lists, sets and watcher values (Stage 3a Task 2).
    "combat_get_floats", "combat_push_float_at", "combat_get_ids",
    # Owned refs and offsets (Stage 3b Task 7).
    "combat_get_ref", "combat_get_offset",
    "combat_get_vec", "combat_get_spheres", "combat_ids_contains",
    # The C counters (T20 slice 20-G1): the setter refusals and the
    # children generation.
    "setter_refusals", "setter_refusals_clear", "children_gen",
    # Articulation's inputs, pushed by value (Stage 3c Task 11).
    "combat_set_rig", "combat_get_rig", "combat_set_player",
    "combat_set_art_dev_override", "combat_set_art_leaf",
    "combat_set_art_detached",
    # The Stage 4c rosters: the planet / sun / delete-me kinds, read whole
    # or lazily, and SetDeleteMe's flag push.
    "combat_roster_objects", "combat_roster_iter", "set_index_set_delete_me",
    # The collision stage's members from the Collidables roster (4c Task 3).
    "combat_collidables",
    # THE BLOCKER's planets, read natively (4c Task 4).
    "combat_k2_planets",
    # The host's deletion pass and active set from the index (4c Task 6).
    "set_index_held_sets", "set_index_delete_me_pending",
    "set_index_flagged_identifiers",
    # The native nebula tracker (Stage 4d Task 1).
    "combat_nebula_step", "combat_nebula_ships_in_armed",
    "combat_nebula_inside_any", "combat_nebula_reset",
    # The native radiation driver (Stage 4d Task 2).
    "combat_radiation_step", "combat_radiation_outage_start",
    "combat_radiation_outage_listed", "combat_radiation_outages",
    "combat_radiation_accumulators", "combat_radiation_reset",
    "combat_radiation_forget",
    # The native defensive-cloak controller (Stage 4d Task 3).
    "combat_defensive_cloak_step", "combat_defensive_cloak_state",
    "combat_defensive_cloak_set", "combat_defensive_cloak_reset",
    "combat_defensive_cloak_tracked", "aitree_is_defensive",
    # The native warp-state step (Stage 4d Task 5).
    "combat_warp_states_step", "combat_warp_sub_step",
    "combat_warp_in_constants",
    # The 16 Hz event rates' native twins (Stage 4d final fix wave).
    "combat_env_event_hz",
    # The part-slot sweep's candidates and the tick's ship list as objects
    # (Stage 4d Task 8).
    "combat_part_stale_ships", "combat_roster_object_list",
    # The AI node table's rows (Stage 5c Task 1): the handler kind of a
    # type, and an AI row's object (spec R4; THE ROW OBJECT TABLE since
    # Stage 7e Task 3).
    "aitree_kind_of", "aitree_object_of",
    # THE ROW OBJECT TABLE (Stage 7e Task 3).
    "combat_row_bind", "combat_row_object", "combat_row_objects",
    "combat_row_forget", "combat_rows_clear",
    # The K1 session in C (Stage 5b Task 2): run_k1, _run_k1, _k1_entry,
    # k1_system and k1_tractor_start forward to these.
    "combat_k1_session_system", "combat_k1_session_tractor",
    "combat_k1_session_run", "combat_k1_session_entry",
    # StartFiring as one C body (Stage 5b Task 3): the descriptors'
    # installer and the fire path's fallback counters (B13).
    "install_start_firing", "fire_fallback_counts", "fire_fallback_reset",
    "fire_native_counts",
    # FireScript's Update as a C callable (Stage 5b Task 5) and its native
    # subsystem-choice RNG draw count (B12).
    "make_fire_update", "combat_ai_fire_rng_draws",
    "make_target_rating", "make_test_course_override",
    # Native subsystems_hidden (Stage 5b Task 6, B9): far_tier's pushes,
    # the C entry and its test twin, the belt-fill count.
    "combat_field_push_tiles", "combat_field_push_belt",
    "combat_field_clear", "combat_subsystems_hidden",
    "combat_subsystems_hidden_native", "combat_field_counts",
    "combat_field_reset_counts",
    # The FireScript target-subsystem sync in C (Stage 5b Task 7, B8):
    # ai_driver._sync_fire_script_target_subsystem is this binding.
    "fire_sync_target_subsystem",
    # A container node's owned `_ais` with its version and the rebind
    # stash (Stage 7c Task 3, spec §5).
    "aitree_set_children", "aitree_list_counts",
    # The native AI nodes and conditions (C runtime phase 2 Task 17,
    # ai_native_objects.h).
    "ai_objects_install", "ai_rebuild", "ai_node_field", "ai_node_set_field",
    "ai_node_fields", "ai_fire_ai_done", "ai_ensure_select_target_initialized",
    # The AI node and condition id lookups (Stage 9+10 Task B6, ai_ids.h).
    "ai_ids_install", "ai_id_init", "condition_script_id_bind",
    "ai_by_id", "condition_script_by_id",
    "condition_by_obj_id", "condition_obj_id_forget",
    "condition_obj_ids_clear",
    # The transform store's off-main queue (Stage 11+12 Task A2,
    # store_offmain.h), applied first by drain().
    "transform_offmain_drain", "transform_offmain_pending",
    "transform_offmain_clear",
    # The other off-main deferrals drain() settles (Track A+B fix round 1,
    # ruling AB-2): the Set rows' membership (frames_rows.h) and an
    # off-main proximity retrigger (proximity_pass.h).
    "set_index_offmain_drain", "proximity_offmain_drain",
)


def missing_bindings() -> list:
    """What this build lacks: ["_dauntless_host"] when the module itself
    did not import, else the names of _REQUIRED_BINDINGS it does not
    have (empty for a current build)."""
    if _h is None:
        return ["_dauntless_host"]
    return [name for name in _REQUIRED_BINDINGS if not hasattr(_h, name)]


# available()'s last TRUE verdict (Stage 6a Task 2; our design): [the _h
# object judged, its __dict__, that dict's length then]. The answer is a
# function of _h's attributes alone, which an imported extension module never
# changes, so a True is reused while the SAME object has the SAME __dict__ of
# the SAME length; anything else re-probes all _REQUIRED_BINDINGS:
# - a test swapping nc._h for a new object (a wrapper, None);
# - a test deleting a binding from the real module IN PLACE
#   (tests/unit/test_native_fast_push.py, tests/unit/test_native_k3_dispatch.py
#   via monkeypatch.delattr): the dict shrinks.
# A False is never stored: deleting binding B after A was deleted and restored
# leaves the length a stored False had, so it would be reused unprobed (review
# I-1), and False is never the hot path (native is unusable, configure raises).
# Residual (a stale True, in no code or test): the same object losing a
# required binding AND gaining another attribute between two calls, or a
# deletion on the module behind a delegating wrapper installed as nc._h. An
# object with no plain __dict__ is never memoised. Holding the object keeps
# its id from being recycled (as _self_check_key does).
_available_true: list = [None, None, -1]


def available() -> bool:
    """The bindings are built and current (missing_bindings is empty).
    A True is reused while `_h` and its attributes stay as they were."""
    h = _h
    if h is None:
        return False
    memo = _available_true
    d = getattr(h, "__dict__", None)
    if memo[0] is h and memo[1] is d and d is not None \
            and len(d) == memo[2]:
        return True
    verdict = all(hasattr(h, n) for n in _REQUIRED_BINDINGS)
    if verdict and type(d) is dict:
        memo[:] = [h, d, len(d)]
    else:
        memo[:] = [None, None, -1]
    return verdict


def _forget_available() -> None:
    """Drop available()'s stored verdict and the object it holds."""
    _available_true[:] = [None, None, -1]


def configure(environ: Mapping[str, str] = os.environ) -> None:
    """Make the mirror live (_go_live). Raises RuntimeError when the
    bindings are missing or stale (naming every missing one) or the
    self-check fails (naming what differed): no kernel has another copy to
    fall back to (M2, M10). `environ` reads nothing since the mirror audit
    went (T20 slice 20-A); 20-Z removes the parameter with its callers.

    Every call pushes the mirror's own state again (the globals, which carry
    the player and the articulation override, every rig and the part
    generation): a test's combat_clear empties them, and a repeat push of
    what the mirror holds changes nothing (Stage 7a §2.3; our design)."""
    _go_live()


def _go_live() -> None:
    """The mirror live: every binding present, the self-check passed, every
    object registered before it given its row (_register_pending), and the
    mirror's own state pushed. Raises RuntimeError otherwise (configure's
    message), changing nothing.

    Going live is all or nothing (Task 2 review M2; our design): a raise
    part-way (a registration, a push) takes back every row it made
    (_take_back_rows), leaves the mirror unconfigured and every pending
    object pending, so no object holds a row that was never pushed and the
    next configure() does the whole job again."""
    global _enabled
    missing = missing_bindings()
    if missing:
        if _h is None:
            raise RuntimeError(
                "native combat: the _dauntless_host module did not import; "
                "fire control is native only -- build it "
                "(cmake --build build -j)")
        raise RuntimeError(
            "native combat: stale build, missing bindings: %s; fire control "
            "is native only -- rebuild (cmake --build build -j)"
            % ", ".join(missing))
    if _enabled is True:
        _push_mirror_state()
        return
    key = _self_check_key()
    if not _self_check_passed_for(key):
        reason = _self_check()
        if reason is not None:
            raise RuntimeError(
                "native combat: self-check failed: %s; fire control is "
                "native only" % reason)
        _self_check_passed[:] = key
    before = {h for h, _ in row_objects()}
    # Live while the rows are made and pushed: a Property one of them
    # references registers (and pushes) at once, and the global pushes run.
    _enabled = True
    try:
        rows = _register_pending()
        _push_mirror_state()
        _push_pending(rows)
    except BaseException:
        _enabled = False
        _take_back_rows([h for h, _ in row_objects() if h not in before])
        raise
    _pending_rows.clear()


def _push_mirror_state() -> None:
    """The mirror's own state, which a test's combat_clear empties: the
    globals (the player and the articulation override with them), every
    rig and the part generation."""
    push_globals()
    _h.art_rig_push_all()
    _h.combat_set_part_gen(_part_gen)


def _take_back_rows(handles) -> None:
    """A failed go-live's rows, undone as forget_rows undoes a row: the
    handle forgotten everywhere Python and the set index hold it, and
    the row freed at the next drain, here (combat_row_forget sets the
    object's handle back to -1, keeping an Object's transform slot, so the
    object's death does not free the row again). Objects still pending stay
    pending."""
    for h in handles:
        obj = _h.combat_row_object(h)
        if obj is None:
            continue
        if _h.handle_of(obj) == h:
            obj.__dict__.pop("_native_pieces_state", None)
            _h.set_index_set_handle(obj, -1)
        _h.combat_row_forget(h)
        _forget_part_caches(h)
        defer_free(h)


# The self-check's verdict for the exact objects it compared: the bindings
# module, its three test bindings, math.dist and the Python density. Its
# answer is a pure function of those, so a repeat _go_live after reset() --
# the per-test reset runs one before every test, ~2 ms of seeded math each
# time, ~70 s over the full suite -- skips it while every one is the SAME
# object (`is`, never id(): the list holds them, so none can be recycled).
# Swapping any of them (a test patching math.dist, or nc._h) re-checks.
_self_check_passed: list = []


def _self_check_key() -> list:
    from engine.appc import nebula_density as nd
    h = _h
    return [h, getattr(h, "combat_k1_kinds", None),
            getattr(h, "combat_test_dist3", None),
            getattr(h, "combat_test_density", None), math.dist, nd.density]


def _self_check_passed_for(key) -> bool:
    return (len(_self_check_passed) == len(key)
            and all(a is b for a, b in zip(_self_check_passed, key)))


def _require_live() -> None:
    """A native entry's one check (our design; Stage 7a spec §2.4): the
    kernels (k0_weapons, k2_phasers, step_scan, k4_update, run_k3, the
    tractor force, the SDK weapon routes), the beam and torpedo feeds
    (_feed_ready), the four damage entries and the subsystem, motion
    publish, nebula and radiation steps. Raises RuntimeError before
    configure(): configure() runs in setup_sdk, before the first load, so
    nothing makes the mirror live lazily and nothing runs a Python copy
    instead (none exists since Stage 3b). A no-op once configured.

    Configured means `_enabled is True`, exactly the C entries' test
    (host_bindings.cc require_configured): a truthy stand-in is not
    configured on either side. The message is shared with them."""
    if _enabled is not True:
        raise RuntimeError(
            "native combat: configure() has not run (it runs in setup_sdk, "
            "before the first load); every native entry needs the mirror "
            "live")


def _unconfigure() -> None:
    """Tests only: back to the state before the first configure(), so a test
    can reach configure()'s failure paths and the deferred registration
    (Stage 7a §2.3). Every row is forgotten first (forget_rows, then the
    mirror cleared): an object has a row only while the mirror is live."""
    global _enabled
    forget_rows()
    if available():
        _h.combat_clear()
    _enabled = False


def reset() -> None:
    """Counts, caches and open kernel sessions cleared, for a test (nothing
    in the engine calls it). The mirror stays live and every row with it
    (Stage 7a §2.3): only `_unconfigure` (tests) goes back before
    configure()."""
    if hasattr(_h, "aitree_roster_no_row"):
        from engine.appc import ai_driver
        ai_driver.reset_roster_refusals()
    for k in _k1_no_fire_py:
        _k1_no_fire_py[k] = 0
    _logged_once.clear()
    _h.setter_refusals_clear()
    # The part-map generation is NOT reset: it is monotonic for the process,
    # so a slot stamped before the reset can never read fresh again.
    _forget_part_caches()
    # Per-class caches: a class patched or re-based since must recompute.
    _kind_by_type.clear()
    _repair_bay_by_type.clear()
    _power_kind_by_type.clear()
    _dmg_classes.clear()
    for k in _dmg_counts:
        _dmg_counts[k] = 0
    for k in _dmg_python:
        _dmg_python[k] = 0
    for k in _dmg_refusals:
        _dmg_refusals[k] = 0
    _dmg_ctx[0] = None
    global _pulse_stale
    if _pulse_stale and _enabled is True:
        # The stale window is closed with no refresh (a test's reset): every
        # property template, which outlives the reset (C runtime phase 2
        # Task 7), reads the launch cache as it stands, resolving nothing
        # (a script the cache has not learned again reads uncached until
        # _cache_tube_launch learns it: _push_slot0_rows_of).
        for h, obj in row_objects():
            if ((h >> _KIND_SHIFT) == _kind("Property")
                    and _h.handle_of(obj) == h
                    and _is_weapon_system_property(obj)):
                _push_slot0_row(obj)
    _pulse_stale = False
    # Unconditional, as counts() reads them: the sensor counts are C's own
    # and need no other binding.
    _h.sensor_reset_counts()
    for k in _k2_steps:
        _k2_steps[k] = 0
    _k2_iids_cache[:] = [None, -1, None]
    _k2_iids_sent[:] = [_K2_UNSENT, -1]
    _k2_present_sent[0] = None
    torpedo_table_clear()
    global _step, _tick_ships
    _step = None
    _tick_ships = None
    for k in _K4_PY_REFUSALS:
        _k4_refusals_py[k] = 0
    _k3_iids_sent[:] = [_K2_UNSENT, -1]
    _k3_view_skips[0] = 0
    _beam_iids_sent[:] = [_K2_UNSENT, -1]
    reset_beam_feed_counts()
    reset_torpedo_feed_counts()
    reset_vfx_feed_counts()
    # Entries a previous test left queued, and a scope it left open, go
    # undelivered (tests/conftest.py resets between tests; nothing in the
    # engine calls reset()).
    _effect_queue.reset()
    # The native nebula tracker's refusal counts and served tracker (their
    # state is not the mirror's; reset() does not clear the mirror).
    _neb = sys.modules.get("engine.appc.nebula_runtime")
    if _neb is not None:
        _neb.reset_module()
    # The native radiation driver's likewise (Stage 4d Task 2).
    _rad = sys.modules.get("engine.appc.radiation")
    if _rad is not None:
        _rad.reset_module()
    # The native defensive-cloak controller's likewise (Stage 4d Task 3).
    _dc = sys.modules.get("engine.appc.defensive_cloak")
    if _dc is not None:
        _dc.reset_module()
    if available():
        _h.combat_k1_reset_counts()
        # A leaked K2 session and its record's pending writes (the binding
        # drops them with the session), and a leaked applier context.
        if _h.combat_k2_open():
            _h.combat_k2_abandon()
        _h.combat_k2_reset_counts()
        _h.combat_set_applier(None)
        _h.combat_k4_reset_counts()
        _h.combat_step_reset_counts()
        _h.combat_sensor_reset_skip_counts()
        _h.fire_fallback_reset()
        _h.combat_field_reset_counts()
        if _h.combat_k3_open():
            _h.combat_k3_abandon()
        _h.combat_k3_reset_counts()
        if _h.combat_k0_open():
            _h.combat_k0_abandon()
        _h.combat_k0_reset_counts()
        _h.combat_step_reset()
        for k in range(len(_COMPUTE_HOME)):
            _h.combat_compute_take(k)
        # The Stage 11+12 sites' timers (7 on). The environment stages'
        # drivers take theirs each call (site_compute_taken), but a test
        # calling a binding directly leaves its count: drained here so a
        # test never inherits another's (the proximity pass's driver,
        # loop._proximity_pass, takes ProxReport's, 13, since Task B3;
        # native_collisions.tick takes Collisions', 12, since Task C1).
        for k in range(_STAGE1112_TIMERS, len(_prof.COMPUTE_ROWS)):
            _h.combat_compute_take(k)
    # Pending frees apply to the mirror they were recorded against, before
    # a test's combat_clear rebuilds it; queued pushes apply too.
    drain()
    _k1_compute.clear()
    # Kernel M's driver (its switch, counts and class watch). Imported here,
    # not at module scope: native_motion imports this module.
    from engine.appc import native_motion
    native_motion.reset()
    from engine.appc import native_subsystems
    native_subsystems.reset()


def counts() -> dict:
    """Since the last reset(): {"native_calls": n, "fallbacks": n} for the
    dispatched sensor queries, and the K1 kernel's {"k1_records": n}
    (sessions run: each returns one record, DONE), "k1_posed" ({"walks",
    "target_aims"}: systems of a posed ship walked, Fire decisions aimed at
    a posed target's offset), "k1_logged" ({"walk_start": walks started;
    "beam_sustain": Fires on a beam already firing and "idle_bank_stop":
    StopFirings of a bank not firing, both pure field writes; beam_edge,
    fire_failed, firing_bank_stop, system_stop: writes plus queue entries;
    tube_launch, dumb_launch, dumb_refused, pulse_launch: the launches;
    "tractor_walk" / "tractor_start": the pump's tractor walks and
    StartFiring's tractor sessions; sdk_dumb_fire, sdk_fire, sdk_can_fire:
    THE SDK ROUTES}), "k1_entries" ({K1Effect name: n}), "k1_launch_reasons"
    ({launch_unresolved, launch_uncached, launch_other: n}: the launches the
    kernel could not make) and "k1_no_fire" ({why: n}: what did not fire
    that tick because the mirror could not answer -- fire control native
    only, R2, R3; the kernel's K1NoFire names, k1_fire_control.h NO FIRE,
    summed with the driver's own, _K1_PY_NO_FIRE; every why is logged once
    per session on stderr). A launch the kernel could not make is counted
    in both k1_launch_reasons and k1_no_fire["launch"].

    K0 (`sim.weapons`, the charging kernel): the kernel's "k0_steps"
    (weapons stepped natively), "k0_records" ({DONE, DEPLETE_STOP,
    RELOADED, WATCH, HOLD_STOP: n}; only DONE is returned), "k0_refusals"
    (what K0 refused by K0Reason name, k0_charging.h REFUSALS: no_row,
    not_weapon_system, stale_row, slot_heal, power_level, parent,
    unrepresentable, unknown_kind; zeros included; that weapon or ship was not
    charged or reloaded that tick, each reason logged once) and
    "k0_logged_writes" (writes a traced session returned: 0 in play, where
    no write goes to Python since Stage 3b), "k0_logged"
    ({deplete_stop, reload, watch}: what were DEPLETE_STOP / RELOADED /
    WATCH records, now logged writes plus queue entries -- combat fire
    events Task 4; those three records are never returned; hold_stop: a
    holding tractor beam its parent's power loss stopped, fire control
    native only) and
    "k0_entries" ({LOOP_STOP, TORPEDO_RELOAD, WATCH}: the queue entries K0
    produced; a throw in next() restores these counters with the session,
    so they do not overcount).

    K2 (`cb.phasers`): the kernel's {"k2_records" (DONE records: one a
    session), "k2_refusals" ({K2Refusal name: n}, k2_beams.h REFUSALS,
    zeros included: what the kernel refused, with its do-nothing outcome,
    each reason logged once), "k2_posed": {"banks", "lock_aims"},
    "k2_batched_contacts": resting contacts queued for the drain,
    "k2_logged_system_stop": offline systems stopped by logged writes, of
    them "k2_logged_firing_system_stop" those with a bank firing, and
    "k2_logged_bank_stop" the walk's stops of a firing bank, with
    "k2_entries" ({K1 effect name: n}: their LOOP_STOP entries; combat fire
    events Task 4), "k2_native_pulses" (damage pulses applied in the walk)
    and "k2_blocked" ({"ship", "planet"}: THE BLOCKER). k2_batched_contacts,
    k2_logged_*, k2_entries and k2_native_pulses are counted when made, so
    a kernel throw (which restores the session), an abandoned session or a
    refused ship or bank (which undo the writes and entries they counted)
    can overcount} (k2_beams.h), plus "k2_present_native" (drained resting
    contacts the drain presented itself: the shield splash, spec 2026-11-02
    §4.4; every one since Stage 9+10 Task E1, native/src/host/
    k2_present.h), "k2_present_gone" (drained ones skipped: an object they
    name was freed or unregistered before the drain),
    "k2_present_unpresentable" (drained ones the drain could not present:
    shields unknown, a power level that indexes no intensity, an instance
    with no view offset; the three sum to the drained contacts) and
    "k2_present_python" (pinned at 0: no Python batch is left).

    can_detect (sensor_detect.h SensorSkips): "sensor_skipped_members"
    ({rock_members, concealment_nebulae, jammed_nebulae: n}): set-list
    members the native can_detect skipped because the mirror cannot name
    them (a row-less ship neither blocks, conceals nor jams).

    The step scan (`cb.eligibility`, shared by K4 and K3): "scan_excluded"
    ({ScanWhy name: n}, step_scan.h, zeros included: ships_list entries
    left out of a step's scan -- no_row, stale, is_dead, not_ship,
    duplicate, set -- each reason logged once).

    K4 (`cb.eligibility`): "k4_runs" (calls decided, refusals included) and
    "k4_refusals" ({K4Refusal name: n}, k4_eligibility.h REFUSALS, zeros
    included: player, nonfinite, frame, set -- the kernel's summed with
    k4_update's own player and frame; each one left no ship eligible that
    step, hull only; each reason logged once).

    K3 (`cb.projectiles`): the kernel's {"k3_runs", "k3_records" (DONE
    records: one a session), "k3_refusals" ({K3Refusal name: n},
    k3_projectiles.h REFUSALS, zeros included; each reason logged once),
    "k3_guide_reasons" / "k3_steer_reasons" ({why: n}: the guide and
    steer_point refusals by detail; projectile_geometry.h SteerWhy, zeros
    included), "k3_posed_steers": n (a posed target's mount or picked spot
    steered natively), "k3_native_attributions" and "k3_native_hits" (hits
    applied natively)}, and the driver's "k3_view_offset_skips" (scan sets
    whose view offset raised: omitted from the context, so a hit there with
    an instance is the resolve_hit refusal).

    The fire path (Stage 5b, spec B13): "fire_fallbacks" ({name: n}, zeros
    included; _dauntless_host.fire_fallback_counts): every hand-back of a
    native fire body to the Python it stands for -- StartFiring's prescan
    (prescan_pending, _system_row, _ship_row, _target_row,
    _sets, _kind, _gate_row: the rows could not answer
    every gate, so the old body called them by name), the K1 session's
    target-list read made in Python (session_target_list) and
    subsystems_hidden's (hidden_*). In stock play
    each should stay 0: one taken is a bug to fix, not a path to keep."""
    sensor = _h.sensor_counts()
    c = {"native_calls": sensor["native"], "fallbacks": sensor["refused"]}
    c.update(_k2_steps)
    if available():
        c.update(_h.combat_k0_counts())
        k1 = _h.combat_k1_counts()
        why = k1["k1_no_fire"]
        for k, n in _k1_no_fire_py.items():
            why[k] = why.get(k, 0) + n
        c.update(k1)
        c.update(_h.combat_k2_counts())
        k4 = _h.combat_k4_counts()
        why = k4["k4_refusals"]
        for k, n in _k4_refusals_py.items():
            why[k] = why.get(k, 0) + n
        c.update(k4)
        c.update(_h.combat_k3_counts())
        c["k3_view_offset_skips"] = _k3_view_skips[0]
        c.update(_h.combat_step_counts())
        c["sensor_skipped_members"] = _h.combat_sensor_skip_counts()
        c["fire_fallbacks"] = _h.fire_fallback_counts()
    return c


def _self_check():
    """Compare the native primitives with THIS interpreter's Python on fixed
    seeded inputs. The native math.dist is CPython 3.11.15's, ported; another
    interpreter may round differently, and then native cannot run (configure
    raises with this reason). Returns the reason, or None; the mirror is
    left as it was. Inputs stay finite: a non-finite drift/freq/seed makes
    the Python density raise where native returns NaN."""
    if not available():
        return ("native combat bindings missing: %s"
                        % ", ".join(missing_bindings()))
    # The kernel's record shape: one record per session, DONE (fire control
    # native only, M3). A kernel with any other kind (RUN_PYTHON, ASK, ...)
    # is a build from before the Python copy was deleted.
    kinds = dict(_h.combat_k1_kinds())
    if kinds != {"DONE": 0}:
        return ("K1 record kinds %r, not {'DONE': 0} (a stale "
                        "build)" % (sorted(kinds.items()),))
    # K0 likewise returns only DONE since Stage 3b (k0_charging.h REFUSALS):
    # a RUN_PYTHON kind is a build from before it.
    if "RUN_PYTHON" in _h.combat_k0_kinds():
        return ("K0 record kinds include RUN_PYTHON (a stale build)")
    # ... and K2 (k2_beams.h REFUSALS): an ASK, CONTACT, ... kind is a build
    # from before it.
    kinds = dict(_h.combat_k2_kinds())
    if kinds != {"DONE": 0}:
        return ("K2 record kinds %r, not {'DONE': 0} (a stale "
                        "build)" % (sorted(kinds.items()),))
    # ... and K3 (k3_projectiles.h REFUSALS): an ASK kind is a build from
    # before it.
    kinds = dict(_h.combat_k3_kinds())
    if kinds != {"DONE": 0}:
        return ("K3 record kinds %r, not {'DONE': 0} (a stale "
                        "build)" % (sorted(kinds.items()),))
    from engine.appc import nebula_density as nd
    from engine.appc.nebula import DEFAULT_FBM_DIALS
    rng = random.Random(20261031)
    for _ in range(256):
        a = (rng.uniform(-2e5, 2e5), rng.uniform(-2e5, 2e5),
             rng.uniform(-2e5, 2e5))
        b = (rng.uniform(-2e5, 2e5), rng.uniform(-2e5, 2e5),
             rng.uniform(-2e5, 2e5))
        native, python = _h.combat_test_dist3(a, b), math.dist(a, b)
        if float(native).hex() != float(python).hex():
            return ("dist3 %s != math.dist %s at %r, %r" % (
                float(native).hex(), float(python).hex(), a, b))
    spheres = [(0.0, 0.0, 0.0, 120.0), (150.0, 20.0, -30.0, 60.0)]
    seed = nd.seed_for(0.0, 0.0, 0.0)
    freq, gain, floor = DEFAULT_FBM_DIALS
    for _ in range(32):
        p = (rng.uniform(-130.0, 220.0), rng.uniform(-130.0, 130.0),
             rng.uniform(-130.0, 130.0))
        drift_t = rng.uniform(0.0, 50.0)
        native = _h.combat_test_density(*p, spheres, seed, freq, gain, floor,
                                        drift_t)
        python = nd.density(*p, spheres, seed, freq, gain, floor, drift_t)
        if float(native).hex() != float(python).hex():
            return ("density %s != python %s at %r" % (
                float(native).hex(), float(python).hex(), p))
    return None


# ── Ids ──────────────────────────────────────────────────────────────────────

def _fid(key: str) -> int:
    fid = _field_ids.get(key)
    if fid is None:
        _field_ids.update(_h.combat_field_names())
        fid = _field_ids[key]
    return fid


def _push_code(name: str) -> int:
    code = _push_codes.get(name)
    if code is None:
        _push_codes.update(_h.combat_push_codes())
        code = _push_codes[name]
    return code


def _kind(name: str) -> int:
    k = _kind_ids.get(name)
    if k is None:
        _kind_ids.update(_h.combat_kinds())
        k = _kind_ids[name]
    return k


# The AiNode and Condition kind ids, resolved once (Stage 6a Task 2; our
# design): a kind's id is the build's, fixed for the process (_kind_ids is
# never cleared). _flags and _push_extras test these first, so an AI row
# skips the Object-side kinds' lookups.
_ai_row_kinds: list = []


def _ai_kinds() -> list:
    """[AiNode kind id, Condition kind id]."""
    kinds = _ai_row_kinds
    if not kinds:
        kinds[:] = (_kind("AiNode"), _kind("Condition"))
    return kinds


#: A ref field's value for a non-None referent the mirror cannot name (an
#: unregistered object, a wrong kind): kRefUnrepresentable in mirror.h. -1 is
#: None. -2 is never "absent": each kernel decides what it does with one
#: (kernel M: an impulse-engine or pod ref of -2 is a refusal, counted
#: motion_refusals["dropped_ref"] (Stage 3e Task 6); any other ref it
#: cannot name is a refusal too, Stage 3c).
REF_NONE = -1
REF_UNREPRESENTABLE = -2


def _slot_of(value):
    """The row handle `value` carries (its native base:
    native/src/host/native_base.h), or None (no row, or no NativeBase)."""
    return _h.handle_of(value)


def _live(h: int) -> bool:
    try:
        _h.combat_dump(h)
    except ValueError:
        return False
    return True


def _call(obj, fn, *args) -> None:
    """A mirror write: `fn(*args)`. A stale handle raises the binding's
    ValueError (Stage 3e spec §2.2; our design): it is a test's bug (a
    combat_clear without forget_rows), never a reason to drop `obj`'s
    row. `obj` names the object the write is for."""
    fn(*args)


# Every value a setter refused (Stage 7b, spec 2026-11-18 §5.2, the Q4
# ruling): {member name: count} since the last reset(), a fresh dict; stock
# reads empty. The counter is C state since T20 slice 20-G1 (native/src/host/
# refusals.h THE COUNTER): the C setters count there, and this is its read.
setter_refusals = _h.setter_refusals


def _handle_of(value, target: str) -> int:
    """`value`'s row handle if it is a registered row of kind `target`, else
    REF_UNREPRESENTABLE (ruling R6): the entry keeps its place."""
    t = _slot_of(value)
    if t is None or (t >> _KIND_SHIFT) != _kind(target):
        return REF_UNREPRESENTABLE
    return t


# (The pulse cannon's charge watcher machinery -- ChargeWatcherField, the
# `_watch_value` pushes and the row-owned value's hand-back -- is gone with
# ruling T10-2: the C weapon_init makes and adopts the watcher and its state
# is the pulse record's, weapons_native.cc THE PULSE CANNON'S CHARGE
# WATCHER; the record parks whole.)


# ── Native damage: the mirror (spec 2026-11-02-native-damage-design.md §4.1) ─
#
# What the native hit and condition chain (native/src/combat/.../damage.h)
# read that no kernel read before: a ShieldSubsystem's face lists, the
# subsystem flags and threshold state, the repair-queue membership, each
# condition watcher's check count and value, the ship's _hurtable, and the
# class facts saying which stock rules a class follows (dmg_class,
# is_ship_class). The face lists are written IN PLACE by Python: every writer
# (damage-map-refresh §6, W1-W7) pushes after mutating, before anything it
# then posts.

#: dmg_class: a subsystem class following ShipSubsystem's leaf predicates or
#: WeaponSystem's aggregate ones (every Subsystem row is a ShipSubsystem's:
#: register raises for any other class, Stage 3e).
DMG_LEAF, DMG_AGGREGATE = 0, 1
# (A subsystem's condition watchers -- their check counts and values, the
# deleted CondWatcherField and push_cond_watch -- are its native record's
# since C runtime phase 2 Task 10 fix round 1: native/src/host/
# subsystems_native.cc THE WATCHERS.)


# ── The articulation pose state (C runtime phase 2 Task 16) ─────────────────
# A ship's poses ({name: (R rows, t)}) and in-flight transitions ({name:
# (pose0, state, u, duration)}) are its native record's members
# (native/src/host/articulation_native.h THE SHIP'S RECORD; mirror.h
# ArtShipState): the native articulation step writes them, the forced
# poses (articulation.force_*) write them whole, and these are every Python
# reader's path -- a fresh dict, or None when absent. An object that is no
# ObjectClass (a test double) answers from its own attributes.
art_poses = _h.art_poses
art_transitions = _h.art_transitions


# ── Owned watchers: the generator's seven, the plant's two ─────────────────
# Their state (the ok flag, values and encoded checks the native shield and
# power pieces read) is the subsystem's native record's since C runtime
# phase 2 Task 10 fix round 1: the adoption, the pushes and the value
# reads and writes are C (native/src/host/subsystems_native.cc THE
# WATCHERS). The deleted ShieldWatchersField / PowerWatcherField and their
# adopt / release / hand-back machinery were here.


# ── Rows ─────────────────────────────────────────────────────────────────────

def register(obj, kind: str) -> None:
    """Give `obj` a mirror row of `kind` ("Object", "Subsystem", "Property",
    "Set", "Ammo", "AiNode", "Condition"; Profile rows are owned by this
    module, one per system map). An "AiNode" / "Condition" row (Stage 5c,
    spec R1/R3: every ArtificialIntelligence and TGCondition, as the first
    statement of its constructor) takes none of the Object-only steps
    (the posed-part registration, K2's seen classes). Every row is entered
    in THE ROW OBJECT TABLE (row_object; the AI walk reads the same table,
    spec R4), and its handle set on the object's native base
    (combat_row_bind; native/src/host/native_base.h): an ObjectClass's
    base already owns its transform slot from construction.

    Live mirror: the row is made and pushed at once. Before the first
    configure() (`import App` builds two objects; a test's `_unconfigure`)
    the object gets NO row: it is recorded, weakly (`_pending_rows`), and
    configure() gives it one (_register_pending; D1, Stage 7a §2.2, our
    design). So an object carries a handle only while its row is pushed, and
    no reader needs to know whether the mirror is live. The class checks
    below raise at registration either way.

    Off the main thread it raises RuntimeError and gives no row (Stage 3e
    spec §2.5; our design): mirror objects are built on the main thread.
    Queueing it would leave a row-less window; a row table
    growing under a released compute's row references is what THE COMPUTE
    TRIPWIRE (mirror.h compute_depth) throws for natively."""
    if not available():
        return
    if _get_ident() != _MAIN_IDENT:
        raise RuntimeError(
            "native_combat.register(%s, %r) off the main thread: mirror "
            "objects are built on the main thread"
            % (type(obj).__name__, kind))
    d = obj.__dict__
    if _h.handle_of(obj) is not None:
        return
    cls = type(obj)
    if _is_torpedo_class(cls):
        return      # row-less by design: the torpedo table mirrors it
    if kind == "Subsystem" and not isinstance(obj, _ship_subsystem_class()):
        raise TypeError(
            "%s is not a ShipSubsystem: only a ShipSubsystem gets a "
            "Subsystem row (the native chain has no other class's rules)"
            % cls.__name__)
    if _enabled is not True:
        _defer(obj, kind)
        return
    _push_all(obj, _register_row(obj, kind))


def _register_row(obj, kind: str) -> int:
    """`obj`'s row of `kind`, made and entered everywhere a handle is
    looked up; nothing pushed. Returns the handle. The handle is set on the
    object first (combat_row_bind: its native base and the row object
    table, together), so a raise below still frees the row with the
    object."""
    d = obj.__dict__
    cls = type(obj)
    if kind == "Object":
        xi, xg = d.get("_xform", (-1, -1))
        h = _h.combat_register(_kind(kind), xi, xg, obj.GetObjID(), id(obj))
    else:
        h = _h.combat_register(_kind(kind))
    try:
        _h.combat_row_bind(h, obj)
    except BaseException:
        defer_free(h)           # no object owns the row: freed at the drain
        raise
    # The native rosters read the handle from the set index (Stage 3e Task
    # 7): a no-op unless obj joined a set before it had a row (a deferred
    # registration, _register_pending; a re-registration after
    # forget_rows).
    _h.set_index_set_handle(obj, h)
    if kind != "AiNode" and kind != "Condition":
        if kind == "Object":
            # And the render roster (Stage 11+12 Task D1, render_roster.h
            # ROWS): a no-op unless obj is a key of the session map already
            # (the same two cases).
            _h.render_roster_rehandle(obj, h)
            _part_registered(obj, h)
        if cls not in _k2_seen_set:
            _k2_seen_set.add(cls)
            _k2_seen.append(cls)
    return h


# Objects registered before the first configure() (D1, Stage 7a §2.2): id ->
# (weakref to the object, its kind), in registration order. Weak: an object
# collected before configure() gets no row. Emptied once configure() has
# made and pushed every row (a failed one leaves it as it was), and by
# forget_rows (every object row-less from there).
_pending_rows: dict = {}

def _defer(obj, kind: str) -> None:
    key = id(obj)
    ent = _pending_rows.get(key)
    if ent is not None:
        if ent[0]() is obj:
            return
        del _pending_rows[key]      # a dead object's id, reused: re-ordered

    def gone(ref, key=key):
        cur = _pending_rows.get(key)
        if cur is not None and cur[0] is ref:
            del _pending_rows[key]

    _pending_rows[key] = (weakref.ref(obj, gone), kind)


def _register_pending() -> list:
    """configure(): a row for every object recorded before it, in
    registration order, nothing pushed yet (every handle exists before any
    push: a reference to an object recorded later resolves), each bound to
    its object's native base. (An AI node's or condition's id entries are
    never deferred: its C __init__ makes its record first, C runtime phase
    2 Task 17.) A failed go-live takes the rows back (_take_back_rows) and
    keeps the list for the next. Returns [(handle, object)] for
    _push_pending."""
    rows = []
    for ref, kind in list(_pending_rows.values()):
        obj = ref()
        if obj is not None and _h.handle_of(obj) is None:
            rows.append((_register_row(obj, kind), obj))
    return rows


def _push_pending(rows) -> None:
    """Push the rows _register_pending made: Sets first, so their frames'
    profile rows exist; then each ship's mount order and `arriving` flag.
    Both are derived from fields other rows own (the ship's slots, since
    Stage 7b Task 3, and the warp engine's slide, Stage 4d), which a row
    holds only from its own push: so they are pushed once every row is."""
    set_kind = _kind("Set")
    rows = sorted(rows, key=lambda row: (row[0] >> _KIND_SHIFT) != set_kind)
    for h, obj in rows:
        if _h.handle_of(obj) == h:
            _push_all(obj, h)
    from engine.appc.ships import ShipClass
    for h, obj in rows:
        if _h.handle_of(obj) == h and isinstance(obj, ShipClass):
            push_mount_order(obj)
            if _h.handle_of(obj) == h:
                _h.warp_push_arriving(obj)


_torpedo_class = [None]


def _is_torpedo_class(cls) -> bool:
    """projectiles.Torpedo (or a subclass): the one class that is row-less
    by design (spec §3; our design)."""
    torp = _torpedo_class[0]
    if torp is None:
        from engine.appc.projectiles import Torpedo
        torp = _torpedo_class[0] = Torpedo
    return issubclass(cls, torp)


def forget_rows() -> None:
    """Test isolation, around a combat_clear(): every C++ row is gone, so
    every handle Python holds is stale. Forget them all at once. Call it
    BEFORE combat_clear(): the torpedo table's refs are read back through
    the row object table first. (No value is handed back to an instance
    dict: every member is its object's native record's, which parks itself;
    T20 slice 20-G1.) Left alone, each stale object's next push would
    raise (Stage 3e; before it
    each dropped itself one push at a time, a cascade quadratic in the
    objects earlier tests left alive). Every such object is row-less from
    here: the only way an engine object is (Stage 3e deleted _drop).
    Each object's handle goes back to -1 (combat_rows_clear: its native
    base); an Object keeps its transform slot, which still frees with it
    (the store is not cleared).

    The classes K2 has seen go too: with no row left, none has been seen
    (its class flags are pushed with the next row of it)."""
    # The torpedo table FIRST (Stage 7b Task 5): its owned refs
    # (`_target_ship`, `_mount_key`'s) are read back through the row object
    # table, which combat_rows_clear empties below.
    torpedo_table_clear()   # owned torpedo values handed back first
    native_kinds = (_kind("Property"), _kind("AiNode"), _kind("Condition"))
    for handle, obj in row_objects():
        if (handle >> _KIND_SHIFT) in native_kinds:
            # A template's, AI node's or condition's record is no row: it
            # stays (phase 2 Tasks 7, 17).
            continue
        obj.__dict__.pop("_native_pieces_state", None)
    # THE ROW OBJECT TABLE (every kind, the AI walk's included): no row is
    # left for it to name, and every live object's handle goes back to -1
    # (its native base: row-less from here, so its death frees no row).
    _h.combat_rows_clear()
    _pending_rows.clear()           # row-less from here too
    # The Profile rows go with the clear too: no set row is left to name
    # one, and the next set push registers its system's row afresh.
    _profiles.clear()
    _profile_sets.clear()
    _h.set_index_clear_handles()    # the rosters' handles (Stage 3e Task 7)
    _discard_pending_rows()
    _forget_part_caches()
    _part_pending.clear()
    _part_leafed.clear()
    bump_part_gen()     # the cleared mirror's generation is back at 1
    _k2_seen.clear()
    _k2_seen_set.clear()
    _k4_marked.clear()      # no row it marked is left (Stage 9+10 A1)
    # Every handle changes (the K2 iids cache is keyed on the map and its
    # version only): the kernels' iids tables, which combat_clear empties,
    # are built afresh and sent again.
    _k2_iids_cache[:] = [None, -1, None]
    _k2_iids_sent[:] = [_K2_UNSENT, -1]
    _k3_iids_sent[:] = [_K2_UNSENT, -1]
    _beam_iids_sent[:] = [_K2_UNSENT, -1]


# ── Deferred frees and off-main pushes (spec 2026-11-03-kernels-off-the-lock
# §2 goal 2, §4, ruling R2) ────────────────────────────────────────────────
#
# Nothing may mutate the mirror tables while a kernel computes (Task 3
# computes with the GIL released). So:
#
# - FREES are recorded, never applied where they happen: a mirror row (its
#   object's dealloc, a replaced Profile row) and an ObjectClass's
#   transform slot (in the same record), with the row's launch module
#   (combat_unregister's k1_launch_module_release) and its part caches. A
#   pending row stays valid, so its handle is not reused, until the drain.
#   The record is NATIVE (native/src/host/native_base.h, the pending-free
#   list): an object's dealloc appends to it with no Python, on whatever
#   thread the death or the collection happened; defer_free appends to the
#   same list, so recorded order is kept across both.
#   (A live object never loses its row: Stage 3e deleted _drop, the one
#   exception that freed at once.)
# - PUSHES made on a thread other than the main one (a weakref callback or
#   an SDK __del__ that ran there: ConditionPulseReady's RemoveRangeCheck pushes
#   `_watch_checks`) are queued. Main-thread pushes keep their direct path.
#   A queued push re-pushes what the object holds AT THE DRAIN, never the
#   value it recorded: a main-thread write in between must not be undone.
#
# drain() applies them, frees first, each in recorded order. Drain points:
# the start of each kernel session (no-op while one is open: a nested
# session's start never frees under its parent), host_loop's tick boundary,
# the GameLoop's own end-of-tick, a paused frame (host_loop.run), both
# mission swaps and reset(). forget_rows() (run BEFORE a test's combat_clear
# rebuilds the mirror) applies no pending row free or push, only the
# transform-slot frees.
#
# A queued push that raises at the drain is logged (once per site) and the
# drain carries on, as the push did inside the __del__ that made it (Python
# reports an exception there and carries on; roadmap decision 13's rule for
# a queued flush). Two stalls are logged once each: more than
# PENDING_FREES_WARN frees pending (no tick ran to drain them: a menu, a
# pre-boot screen), and a drain at a tick boundary skipped because a kernel
# session is still open there (a leaked session: K1 nests, so the next begin
# does not throw).
#
# The push list is a deque (append and popleft are atomic under the GIL on
# any thread); the free list is native, touched only with the GIL held. The
# Python a drain runs may record more of either.

# _get_ident / _MAIN_IDENT: defined at the top of the module (before its
# imports), see there.
# (weakref to the object, re-push function, its argument, label)
_pending_pushes: collections.deque = collections.deque()
# More pending frees than this is logged once (a stalled drain).
PENDING_FREES_WARN = 10_000
# The keys _log_once has logged (reset() forgets them).
_logged_once: set = set()


def _log_once(key, message) -> None:
    """One stderr line per `key`, the first time. `message` is the line, or
    a callable making it, called only then (a caller whose line costs a
    registry lookup or a name to build passes one)."""
    if key in _logged_once:
        return
    _logged_once.add(key)
    if callable(message):
        message = message()
    sys.stderr.write("[native-combat] %s\n" % message)


def _k1_no_fire(why: str, message: str) -> None:
    """Fire control's driver-side no-fire (fire control native only, R2,
    R3): counted under `why` (_K1_PY_NO_FIRE) and logged once per why."""
    _k1_no_fire_py[why] += 1
    _log_once(("k1_no_fire", why), "fire control: %s -- does not fire "
              "(no_fire %s)" % (message, why))


#: What each of the kernel's K1NoFire whys means, for its one log line.
_K1_NO_FIRE_TEXT = {
    "tractor_row": "a tractor walk the mirror cannot read",
    "stale_row": "a row the walk reads is unnamed or freed",
    "stub_or_unplaced": "a ship with no real IsDead or no valid transform",
    "pulse_ship_target": "a pulse system with no live target-list entry",
    "pulse_module": "a pulse module unresolved, or its power setting out "
                    "of range",
    "ammo_row": "a torpedo ammo slot names no live ammo row",
    "part_stale": "a posed ship's part slot is not current (its part "
                  "resolution raised: retried every step)",
    "unslotted_ship": "a ship in the pump has no mirror row",
    "gate": "a pump gate the mirror could not answer",
    "structure": "a weapon system's child structure the walk cannot follow",
    "not_k1_system": "a held weapon system of no fire-control kind",
    "can_fire": "a weapon's CanFire the mirror could not answer",
    "decision": "a Fire decision the mirror could not make",
    "launch": "a launch the kernel cannot make (k1_launch_reasons)",
    "walk": "a mid-walk read the mirror could not answer",
    "reseed": "single fire's reseed with a child the mirror cannot name "
              "(skipped)",
    "retry": "a retry target the mirror cannot read (treated as gone)",
    "is_dead": "a retry target whose IsDead the mirror cannot answer "
               "(treated as gone)",
}


def _k1_log_kernel_no_fires(names) -> None:
    """The kernel's no-fire whys counted for the first time (a DONE
    record's no_fire_new): one line each (fire control native only, R2)."""
    for name in names:
        _log_once(("k1_no_fire", name), "fire control: %s -- does not fire "
                  "(no_fire %s)" % (_K1_NO_FIRE_TEXT.get(name, name), name))


def _off_main() -> bool:
    return _get_ident() != _MAIN_IDENT


def defer_free(h=None, xform=None) -> None:
    """Record a free in the native list a dying App object records in: row
    `h` and/or transform slot `xform` (index, generation)."""
    _h.combat_defer_free(-1 if h is None else h,
                         *((-1, -1) if xform is None else xform))
    if _h.combat_pending_free_count() > PENDING_FREES_WARN:
        _warn_pending_frees()


def _warn_pending_frees(count=None) -> None:
    """More than PENDING_FREES_WARN frees recorded and none drained: one
    line. Checked where a free is recorded from Python (defer_free) and
    where a drain takes them (an object's dealloc runs no Python, so a pile
    of its frees is seen when the drain finally comes)."""
    try:
        _log_once("pending_frees",
                  "%d mirror frees pending, more than %d: nothing has "
                  "drained them (no tick ran?)"
                  % (_h.combat_pending_free_count() if count is None
                     else count, PENDING_FREES_WARN))
    except Exception:
        pass


def _queue_push(obj, fn, arg, label) -> None:
    """A push `fn(obj, arg)` made off the main thread, for the drain."""
    _pending_pushes.append((weakref.ref(obj), fn, arg, label))


class _NoObject:
    """The weakly referenceable owner of a queued push that takes no object
    (push_globals)."""


_NO_OBJECT = _NoObject()


def _main_or_queue(label, replay=None):
    """Decorator for a module-level mirror push (Stage 3e spec §2.6; our
    design): called on the main thread it runs; called off it (a finalizer
    or an SDK __del__ that ran on another thread) it is queued for the
    drain and writes nothing on the other thread, where a released compute
    may be reading the rows. The drain runs, on the main thread, `replay`
    if given, else the push itself, with the queued call's arguments.

    Every decorated push reads the state it writes from its objects when it
    runs (its other arguments only name WHAT to push: a field, a which), so
    re-running it at the drain writes what they hold THEN -- the row state
    a main-thread call at the drain makes, never an older value over a
    newer main-thread write. A push whose arguments carry state or order
    (the torpedo table's append/remove) has a `replay` that reads it at
    the drain instead.

    The entry is held by the first argument, weakly (a collected object's
    push is skipped), or by _NO_OBJECT for a push with none. A None first
    argument is not queued: the push runs as called, so it must not write
    for None (no decorated push is given None; push_arriving, whose None
    was a no-op, is C since T20 slice 20-WE). A queued push that meets a stale handle at the
    drain is logged once there, as every queued push (drain)."""
    def wrap(fn):
        run = fn if replay is None else replay

        @functools.wraps(fn)
        def push(*args):
            if _get_ident() != _MAIN_IDENT:
                if not args:
                    _queue_push(_NO_OBJECT, _run_queued, (run, None), label)
                    return None
                if args[0] is not None:
                    _queue_push(args[0], _run_queued, (run, args[1:]), label)
                    return None
            return fn(*args)
        return push
    return wrap


def _run_queued(obj, arg) -> None:
    fn, rest = arg
    if rest is None:
        fn()
    else:
        fn(obj, *rest)


def _session_open() -> bool:
    return bool(available() and (
        _h.combat_k0_open() or _h.combat_k1_depth() or _h.combat_k2_open()
        or _h.combat_k3_open()))


def _free_entry(entry):
    """A native record (handle, index, generation), -1 for none, as
    _apply_free's arguments: (row handle or None, (store, transform handle)
    or None)."""
    h, xi, xg = entry
    if xi < 0:
        return (None if h < 0 else h), None
    return (None if h < 0 else h), (_get_store(), (xi, xg))


def _apply_batch(frees, rows: bool) -> None:
    """Apply a batch combat_take_frees took, in order (`rows` False: the
    transform slots only, _discard_pending_rows). An apply that raises
    consumes its own entry (as the old deque's popleft did) and puts every
    later one back in front of the native list, in order, before the raise
    escapes: a taken batch is never lost."""
    i = 0
    try:
        for i, entry in enumerate(frees):
            if rows:
                _apply_free(*_free_entry(entry))
            else:
                _apply_free(None, _free_entry(entry)[1])
    except BaseException:
        tail = frees[i + 1:]
        if tail:
            _h.combat_requeue_frees(tail)
        raise


def _apply_free(h, slot) -> None:
    if slot is not None:
        try:
            slot[0].free(*slot[1])
        except Exception:
            # A store reset (tests) or interpreter teardown can invalidate
            # the handle first.
            pass
    if h is not None:
        _forget_part_caches(h)
        try:
            _h.combat_unregister(h)
        except Exception:
            pass        # a combat_clear may have freed it


def drain(boundary: bool = False) -> None:
    """Apply every pending free, then every queued push, in recorded order,
    on the main thread with the GIL held. Nothing while a kernel session is
    open, and nothing when called off the main thread. What a push's own
    Python records (a collection it triggers) waits for the next drain. A
    push that raises is logged once per site; the rest still apply.
    `boundary`: a tick boundary, where no session should be open, so a
    skipped drain there is logged once.

    First, the transform store's off-main records (Stage 11+12 Task A2,
    spec 2026-11-20 ruling 6; store_offmain.h): a position / rotation write
    or a free another thread made, applied in the order made (a record
    whose slot went stale first is skipped, logged once; a write a later
    main-thread door write to the same slot field superseded is dropped,
    _main_or_queue's rule; final review W-3). They are store
    writes, which the main thread may make while a kernel session is open,
    so they do not wait for one to close.

    Then the other writes another thread deferred to here because a
    released compute reads what they write (Track A+B fix round 1, ruling
    AB-2): the Set rows' set-manager membership an off-main AddSet /
    RemoveSet left unsettled (frames_rows.h), and an off-main
    ProximityCheck.SetTriggerType's re-arm, which drops the pass's table
    for the next pass to rebuild (proximity_pass.h). Neither is a kernel
    session's state, so neither waits for one to close either."""
    if _off_main():
        return
    _h.transform_offmain_drain()
    _h.set_index_offmain_drain()
    _h.proximity_offmain_drain()
    if not (_pending_pushes or _h.combat_pending_free_count()):
        return
    if _session_open():
        if boundary:
            _log_once("boundary_session",
                      "a drain at the tick boundary was skipped: a kernel "
                      "session is still open (K0 %d, K1 depth %d, K2 %d, "
                      "K3 %d); frees and queued pushes wait until it closes"
                      % (_h.combat_k0_open(), _h.combat_k1_depth(),
                         _h.combat_k2_open(), _h.combat_k3_open()))
        return
    pushes = _pending_pushes
    while True:
        frees = _h.combat_take_frees()
        if not frees:
            break
        if len(frees) > PENDING_FREES_WARN:
            _warn_pending_frees(len(frees))
        _apply_batch(frees, True)
    for _ in range(len(pushes)):
        # Only the main thread pops; workers append at the right. The
        # entry leaves the queue after it ran (a nested drain may have
        # taken it already: the `remove` below).
        entry = pushes[0]
        ref, fn, arg, label = entry
        obj = ref()
        try:
            if obj is not None:
                fn(obj, arg)
        except Exception as e:
            site = (getattr(fn, "__qualname__", repr(fn)), label)
            if site not in _logged_once:
                _log_once(site, "a queued push (%s, %s) raised at the "
                          "drain: %r; the drain carries on"
                          % (site[0], label, e))
                traceback.print_exception(e, file=sys.stderr)
        finally:
            if pushes and pushes[0] is entry:
                pushes.popleft()
            else:                   # a nested drain took it already
                try:
                    pushes.remove(entry)
                except ValueError:
                    pass


def _discard_pending_rows() -> None:
    """forget_rows: the mirror was rebuilt (combat_clear), so no pending row
    free or push may reach it. Transform-slot frees still apply: the store
    was not cleared."""
    _pending_pushes.clear()
    while True:
        frees = _h.combat_take_frees()
        if not frees:
            break
        _apply_batch(frees, False)


def pending_frees() -> list:
    """(row handle or None, (store, transform handle) or None) per pending
    free, in recorded order."""
    return [_free_entry(e) for e in _h.combat_pending_frees()]


def pending_pushes() -> list:
    """(object or None if collected, label) per queued push, in recorded
    order."""
    return [(ref(), label) for ref, _fn, _arg, label in _pending_pushes]


def unregister_handle(h: int) -> None:
    """Records the free of row `h` (drain() applies it): a replaced
    Profile row, which has no object to record it."""
    defer_free(h)


def _obj_id_findable(obj, _findable) -> None:
    """engine.core.ids' hook: `obj` left (or rejoined) the id registry.
    Python's probe walk (SensorSubsystem.probes) skips an id that does not
    resolve; native can_detect's finds its probes by obj_id in the mirror,
    where a collected object's row waits for the drain. So the row's obj_id
    lookup follows the registry. Queued off the main thread, like a push."""
    h = _h.handle_of(obj)
    if h is None or not available() or (h >> _KIND_SHIFT) != _kind("Object"):
        return
    if _off_main():
        _queue_push(obj, _push_obj_id_findable, None, "obj_id_findable")
        return
    _push_obj_id_findable(obj, None)


def _push_obj_id_findable(obj, _arg) -> None:
    """Whether `obj`'s id resolves to it now, pushed to its row. A stale
    handle raises the binding's ValueError, like every other push (Stage
    3e; only a test's combat_clear without forget_rows makes one)."""
    h = _h.handle_of(obj)
    if h is None:
        return
    _h.combat_set_obj_id_findable(
        h, _ids.get_object_by_id(obj.GetObjID()) is obj)


_h.ids_set_findable_hook(_obj_id_findable)   # object_ids.h THE FINDABLE HOOK


#: Subsystem.weapon_kind by class, in isinstance order (a bank is not a
#: system: PhaserBank derives from WeaponSystem, not PhaserSystem).
_WEAPON_KINDS = None
_kind_by_type: dict = {}


def _weapon_kind(obj) -> int:
    return _weapon_kind_of_class(type(obj))


def _weapon_kind_of_class(cls) -> int:
    global _WEAPON_KINDS
    k = _kind_by_type.get(cls)
    if k is None:
        if _WEAPON_KINDS is None:
            from engine.appc import weapon_subsystems as ws
            _WEAPON_KINDS = ((ws.PhaserSystem, 1), (ws.PulseWeaponSystem, 2),
                             (ws.TractorBeamSystem, 3), (ws.TorpedoSystem, 4),
                             (ws.PhaserBank, 5), (ws.PulseWeapon, 6),
                             (ws.TractorBeam, 7), (ws.TorpedoTube, 8))
        k = 0
        for klass, kind in _WEAPON_KINDS:
            if issubclass(cls, klass):
                k = kind
                break
        _kind_by_type[cls] = k
    return k


def _posed_flag(ship) -> int:
    """1 while some part of `ship` is drawn off its NIF pose, else 0.

    The Python mount and target-offset transforms
    (`articulation.part_transform_point`) return the authored point ITSELF
    for a part whose current pose passes `part_pose.is_identity`, so a
    rigged ship with every part there answers exactly as an unrigged one
    (Task 6b exactness check, tests/unit/test_native_posed_flag.py) and the
    native identity path may walk it. A part with no entry in
    pose state reads IDENTITY (`pose_for_part`), so the poses
    present are the only ones that can be off it -- no rig lookup.

    Mark's convention: a hull's natural mesh pose is its red-alert pose, so
    a Bird of Prey in a fight (an NPC with a target is in "red") reads 0.
    Mid-transition, swung for cruise, or SPV-forced off identity reads 1:
    the kernels then read its pose table and its subsystems' part slots
    (posed parts, Task 4), and a slot that is not current falls back to
    Python (part_stale).

    Never resolves the ship's leaf: `articulation.leaf_for` on a ship whose
    script is not set yet would cache "" for good. Reads the owned pose
    state (art_poses, Stage 3c Task 13)."""
    poses = art_poses(ship)
    if not poses:
        return 0
    from engine.appc.part_pose import is_identity
    for pose in poses.values():
        if not is_identity(pose):
            return 1
    return 0


def _flags(obj, h) -> dict:
    k = h >> _KIND_SHIFT
    if k == _kind("Object"):
        from engine.appc.nebula import MetaNebula
        from engine.appc.objects import DamageableObject
        from engine.appc.ships import ShipClass
        # Class facts, by what the class IS (Stage 3e spec §3; the Appc
        # contract: no override and no patch is obeyed, and nothing here
        # calls Python). They stand in for the old implements() flags,
        # which in the engine reduced to these (the class scan,
        # tests/unit/test_stage3e_class_facts.py): GetSensorSubsystem,
        # GetCloakingSubsystem and GetShields are ShipClass's alone, and
        # IsDead is DamageableObject's.
        # The rock flag is no class fact: the record's own (rocks_native.h
        # THE FLAG; C runtime phase 2 Task 12), written by C, never here.
        return {
            "is_meta_nebula": int(isinstance(obj, MetaNebula)),
            # The native nebula tracker visits every MetaNebula (its own
            # body; Ruling OVR-1 retired R5's override check, AUD-3).
            "nebula_stock": int(isinstance(obj, MetaNebula)),
            # 0: the target reads dead in K1/K2/K3 (a Planet's IsDead is
            # TGObject's truthy stub in Python); the firing ship hands back.
            "is_damageable": int(isinstance(obj, DamageableObject)),
            "has_posed_parts": (_posed_flag(obj)
                                if isinstance(obj, ShipClass) else 0),
            # K2's shields_block, the sensor getters, the render feed's
            # items and the native hit all answer for a ShipClass only.
            "is_ship_class": int(isinstance(obj, ShipClass)),
            # Weapon.FireDumb's warp-in hold (K1's native dumb fire).
            "arriving": _h.warp_arriving_flag(obj),
            # The native radiation driver's and warp-state step's warp
            # engine lookup and the native defensive-cloak controller's
            # getters read the record, whatever the class overrides
            # (Ruling OVR-1 retired R5's override checks, AUD-3): always 1.
            "warp_lookup_stock": 1,
            "def_ship_stock": 1,
            # The native warp-state step's hold and guards read the record
            # and write the store for any ShipClass, whatever its class
            # overrides (Ruling OVR-1/OVR-3 retired R5's override check).
            "warp_hold_stock": int(isinstance(obj, ShipClass)),
        }
    if k == _kind("Subsystem"):
        # has_shields is not here: the mirror derives it from _max_shields.
        return {"weapon_kind": _weapon_kind(obj),
                # The condition chain's rules for this class (damage).
                "dmg_class": _dmg_class(type(obj)),
                # The native power piece's rules for this class.
                "power_kind": _power_kind(type(obj)),
                # The native repair piece runs this class's Update.
                "is_repair_bay": _is_repair_bay(type(obj)),
                # The native radiation driver's IsWarping reads the record
                # (Ruling OVR-1, AUD-3): always 1.
                "is_warping_stock": 1,
                # The native warp-state step's bodies: what the class IS.
                "warp_in_kind": _warp_in_kind(type(obj))}
    return {}


def _warp_in_kind(cls) -> int:
    """The native warp-state step's class fact for a subsystem class (native
    App layer Stage 4d Task 5): 0 for a class that is not a
    WarpEngineSubsystem (the step's isinstance check passes it over), 1 for
    one. By what the class IS: the step runs its own C body and constants,
    whatever a subclass overrides or a patch assigns (Ruling OVR-1 retired
    R5's override check and its value 2, AUD-3)."""
    from engine.appc import subsystems
    return int(issubclass(cls, subsystems.WarpEngineSubsystem))


_repair_bay_by_type: dict = {}


def _is_repair_bay(cls) -> int:
    """1 for a RepairSubsystem class (the native repair piece,
    subsystem_step.h THE REPAIR PIECE), by what the class IS: a subclass's
    own override is not honoured (spec §3 "Mods and patches (Part A)")."""
    k = _repair_bay_by_type.get(cls)
    if k is None:
        from engine.appc.subsystems import RepairSubsystem
        k = _repair_bay_by_type[cls] = int(issubclass(cls, RepairSubsystem))
    return k


_POWER_KINDS = None
_power_kind_by_type: dict = {}


def _power_kind(cls) -> int:
    """Which power rules a subsystem class has, for the native power piece
    (subsystem_step.h THE POWER PIECE): 3 a plant (PowerSubsystem.Update),
    2 the cloak's rules (draw from the reserve while trying to cloak), 1 the
    tractor's (a firing beam wanted, then PoweredSubsystem's draw), 0
    PoweredSubsystem's draw,
    -1 none (not a consumer: the pump hands such a ship's piece to Python).
    By what the class IS: a subclass's own override of those methods is not
    honoured (spec §3 "Mods and patches (Part A)")."""
    global _POWER_KINDS
    k = _power_kind_by_type.get(cls)
    if k is None:
        if _POWER_KINDS is None:
            from engine.appc import subsystems as ss
            from engine.appc import weapon_subsystems as ws
            _POWER_KINDS = ((ss.PowerSubsystem, 3), (ss.CloakingSubsystem, 2),
                            (ws.TractorBeamSystem, 1),
                            (ss.PoweredSubsystem, 0))
        k = -1
        for klass, kind in _POWER_KINDS:
            if issubclass(cls, klass):
                k = kind
                break
        _power_kind_by_type[cls] = k
    return k


@_main_or_queue("push_posed_parts")
def push_posed_parts(ship) -> None:
    """Re-push the ship's has_posed_parts flag (`_posed_flag`) and its pose
    table (`_push_pose_table`), read from its pose state: a Python write of
    its poses (the SPV's articulation.force_*),
    SetupProperties just gave it a script, or a part was severed / the
    severed parts were forgotten (part_severance: the table's detached
    bits, synchronously -- MAP R6). The native articulation step derives
    both itself for the poses it moves (Stage 3c Task 12), so this serves
    only those Python writes. The flag reads only the current poses (never
    the rig)."""
    h = _h.handle_of(ship)
    if h is not None:
        flag = _posed_flag(ship)
        _call(ship, _h.combat_set_i, h, _fid("has_posed_parts"), flag)
        if _h.handle_of(ship) is not None:
            _push_pose_table(ship, h, flag)


# ── Posed parts: pose tables, part slots, mount order ────────────────────────
# Spec docs/superpowers/specs/2026-11-01-native-combat-posed-parts-design.md
# §4.1-4.3, map docs/reference/engine/native-combat/posed-parts-map.md §2-3.
#
# Python is the ONLY resolver of which part a mount sits on. Per ship it
# pushes the pose table (one entry per `articulation.posed_part_names` name,
# in that order; empty while has_posed_parts is 0) and the mount order (its
# subsystems in `combat._iter_subsystems` order); per subsystem the part
# slot, stamped with the global part-map generation at resolution.
#
# Every input of the resolution bumps the generation (`bump_part_gen`):
# SetPhysicalParent, the SPV preview overlay, a leaf's model or derived boxes
# learned, a rig snapshot, a subsystem's `_position` / `_property`, and a
# change of the table's names under resolved slots. A slot stamped with an
# older generation is "not resolved": the kernel falls back. So a missed
# trigger can only cost speed, never give a wrong part. The generation is
# monotonic for the process (never reset), and starts at 1 natively, so a
# never-resolved slot (stamp 0) is stale.

_part_gen = 1
# ship handle -> the names of the pose table last pushed for it, recorded
# once its leaf is known (_push_pose_table): the order the mirror's table
# is in. Learning the leaf re-pushes the table in posed_part_names order
# (_art_leaf_written), and a push in another order moves _part_gen. Hull
# pieces index these names (hull_bounds.push_native_pieces). ⚠️ The
# mirror's order can still LAG posed_part_names: a rig snapshot, restore
# or reset bumps the generation without a push. Until the next
# resolve_part_slots pushes
# the new order, the emitter item (host_bindings.cc
# render_feed_emitter_lights) sends a rig whose registration names
# differ from this entry to Python (our design).
_slot_names: dict = {}
# ship handle -> the _part_gen its slots were last resolved at
_resolved_gen: dict = {}

# THE PENDING SET (phase 6 A3): resolve_stale_part_slots runs ~4x a tick, and
# almost always finds nothing stale, so it skips its scan of `ships` unless a
# ship may be. A ship is stale (today's test) when its handle's _resolved_gen
# is not _part_gen; resolving it does anything only once its leaf is known
# (_leaf_known). So the scan is needed only while some LEAFED handle may be
# stale, and every way one becomes so is an event:
#   * the generation moves (bump_part_gen): every leafed handle, until a
#     sweep at that generation: `_part_swept != _part_gen`;
#   * a leafed handle appears: register (a leaf already known), or the leaf
#     becomes known on a registered row (_art_leaf_written: the record's
#     leaf member, written only by articulation_native.cc);
#   * a _resolved_gen entry goes: _forget_part_caches() (every handle:
#     `_part_swept = 0`), push_mount_order (bumps too), a freed row (dead).
# A handle leaves the pending set only when its resolution stamps it fresh
# (resolve_part_slots), a sweep finds it already fresh (stamped at this
# generation: a leaf written again over resolved slots), or it can do nothing
# (its leaf is unknown again; its row is freed). A resolution that does not
# stamp (it raised, its table could not be pushed, the row changed, the
# generation moved under it) leaves it pending, as does a ship absent from this
# sweep's `ships`: a later sweep of another list still finds it. When the
# generation moved, a sweep ends by making "every leafed handle" explicit: the
# ones still stale, by state (_part_prune). The sweep resolves exactly what the
# old Python scan did (same ships, same order, same test), but finds them by
# one native pass over `ships` (combat_part_stale_ships; Stage 4d Task 8):
# while the generation has not moved only a pending ship can be stale with a
# leaf, so a pending ship in no list (a dead ship a script still holds; the
# Stage 4 exit check's fight, which held an earlier run's nine) costs one C
# pass a call, never a Python scan of the list.
_part_pending: dict = {}        # leafed handle -> None, maybe stale
_part_leafed: "weakref.WeakValueDictionary[int, object]" = \
    weakref.WeakValueDictionary()
_part_swept = 0                 # the _part_gen the last prune ran at
# Moves at every write that can make a ship stale or pending while a sweep
# runs (bump_part_gen, _forget_part_caches, a handle marked pending): the
# sweep then finds its remaining candidates again (resolve_stale_part_slots;
# Stage 4d Task 8).
_part_epoch = 0


def part_gen() -> int:
    """The current part-map generation (what a fresh slot is stamped with)."""
    return _part_gen


def bump_part_gen() -> None:
    """An input of the part-slot resolution changed: every slot resolved so
    far reads stale. Pushed at once (a kernel may run before the next step
    boundary). Counted before the first configure() too -- nothing is
    pushed then, and configure() pushes the generation."""
    global _part_gen, _part_epoch
    _part_gen += 1
    _part_epoch += 1
    if _enabled is True:
        if _off_main():         # the generation as it stands at the drain
            _queue_push(_PART_GEN, _push_part_gen, None, "part_gen")
            return
        _h.combat_set_part_gen(_part_gen)


class _PartGen:
    """The weakly referenceable owner of a queued part-generation push."""


_PART_GEN = _PartGen()


def _push_part_gen(_owner, _arg) -> None:
    if _enabled is True:
        _h.combat_set_part_gen(_part_gen)


def _forget_part_caches(h=None) -> None:
    global _part_swept, _part_epoch
    _part_epoch += 1
    if h is None:
        _slot_names.clear()
        _resolved_gen.clear()
        _part_swept = 0         # every leafed handle is stale
    else:
        _slot_names.pop(h, None)
        _resolved_gen.pop(h, None)
        # A freed row: its handle names no object any more.
        _part_pending.pop(h, None)
        _part_leafed.pop(h, None)


def _part_mark(obj) -> None:
    """`obj`'s row may have stale slots it can now resolve: its leaf became
    known (_art_leaf_written), or it registered with one (THE PENDING SET)."""
    global _part_epoch
    h = _h.handle_of(obj)
    if h is not None and _leaf_known(obj) is not None:
        _part_leafed[h] = obj
        _part_pending[h] = None
        _part_epoch += 1


def _part_registered(obj, h) -> None:
    """register: a new Object row. Pending if its leaf is known already."""
    _part_mark(obj)


def _part_prune() -> None:
    """After a sweep at a generation not swept before: "every leafed handle
    is pending" becomes explicit -- the ones still stale, by state, join the
    pending set (whose own members stay: each leaves only as THE PENDING
    SET says)."""
    global _part_swept, _part_epoch
    gen = _part_gen
    resolved = _resolved_gen
    for h, obj in list(_part_leafed.items()):
        if (_h.handle_of(obj) == h and resolved.get(h) != gen
                and _leaf_known(obj) is not None):
            _part_pending[h] = None
    _part_swept = gen
    _part_epoch += 1


def _art_leaf_written(obj) -> None:
    """A ship's leaf was written (articulation_native.cc write_leaf: its
    record member, the row's leaf id with it): the part-slot resolution's
    bookkeeping -- its row pending (THE PENDING SET), since a ship whose
    leaf was unknown was never resolved, and its pose table re-pushed in
    posed_part_names order (_leaf_learned)."""
    _part_mark(obj)
    _leaf_learned(obj)


def _leaf_learned(obj) -> None:
    """A registered ship's leaf became known: re-push its pose table now.
    Before the leaf it went in sorted(poses) order (_pose_names); from now
    on it must be in posed_part_names order, which the hull pieces (synced
    by the same push) and an emitter registration index at once. Waiting
    for the next step boundary's resolve_part_slots left a window in which
    a collision read the wrong part's pose (our design)."""
    if _leaf_known(obj) is None:
        return
    h = _h.handle_of(obj)
    if h is None or (h >> _KIND_SHIFT) != _kind("Object"):
        return
    from engine.appc.ships import ShipClass
    if not isinstance(obj, ShipClass):  # _push_extras' is_ship_class rule
        return
    if _off_main():
        _queue_push(obj, _repush_leaf_table, None, "part_leaf")
        return
    _repush_leaf_table(obj, None)


def _repush_leaf_table(obj, _arg) -> None:
    h = _h.handle_of(obj)
    if h is not None:
        # A leaf may be learned mid-walk; an unencodable table stays as last
        # pushed (the slots stay stale, the kernels' fallback).
        _push_pose_table(obj, h, _posed_flag(obj))


def _leaf_known(ship):
    """The ship's hardpoint leaf if `articulation.leaf_for` already cached a
    non-empty one, else None. Never resolves it (MAP R5: on a ship whose
    script is not set yet, leaf_for would cache "" for good)."""
    leaf = _h.art_leaf(ship)
    return leaf if isinstance(leaf, str) and leaf else None


def _pose_names(ship) -> tuple:
    """`articulation.posed_part_names(ship)` once the leaf is cached (it
    then never resolves it). Before that, the names the pose dict holds,
    sorted -- what posed_part_names gives for a rig-less leaf; no slot can
    have been resolved against them (resolution needs the leaf)."""
    if isinstance(_h.art_leaf(ship), str):
        from engine.appc import articulation
        return articulation.posed_part_names(ship)
    poses = art_poses(ship)
    return tuple(sorted(poses)) if poses else ()


def _pose_table(ship, names) -> list:
    """One (r9, t3, identity, detached) per name, read exactly as
    `articulation.pose_for_part` and `part_severance.is_detached` read
    them: a name with no entry in the dict is IDENTITY."""
    from engine.appc import part_pose
    poses = art_poses(ship) or {}
    detached = getattr(ship, "_parts_detached", None) or ()
    out = []
    for name in names:
        pose = poses.get(name, part_pose.IDENTITY)
        R, t = pose
        out.append((tuple(float(R[i][j]) for i in range(3) for j in range(3)),
                    (float(t[0]), float(t[1]), float(t[2])),
                    bool(part_pose.is_identity(pose)),
                    name in detached))
    return out


def _push_pose_table(ship, h, flag, names=None) -> bool:
    """Push the pose table: empty while `flag` (has_posed_parts) is 0 --
    the kernel never reads it then. Once the ship's leaf is known, every
    push records its names in `_slot_names` (flag 0 too: they are what a
    slot resolved now would index), and names that differ from the last
    recorded ones bump the generation first (R11): anything resolved
    against them -- part slots, an emitter registration -- indexes another
    table. A table that cannot be encoded pushes nothing and keeps the row
    (Stage 3e; our design: before it, every caller but the mid-walk heal
    dropped the row): the table stays as last pushed and the part-map
    generation moves on, so every slot resolved against it reads stale
    and the kernels' fallback holds (k1_no_fire part_stale), logged once
    per class. True when it was pushed."""
    leafed = _leaf_known(ship) is not None
    if not flag:
        entries = []
        if leafed and names is None:
            try:
                names = _pose_names(ship)
            except (TypeError, ValueError, OverflowError, IndexError):
                names = None    # not recorded; nothing indexes an empty table
    else:
        try:
            if names is None:
                names = _pose_names(ship)
            entries = _pose_table(ship, names)
        except (TypeError, ValueError, OverflowError, IndexError) as e:
            _log_once(("pose_table", type(ship).__name__),
                      "a %s's pose table cannot be encoded (%r): nothing "
                      "pushed, its part slots stay stale"
                      % (type(ship).__name__, e))
            # The slots resolved against the table last pushed must not
            # read fresh: the generation moves on (they re-resolve, and
            # meet this again, at each step boundary).
            bump_part_gen()
            return False
    if leafed and names is not None:
        names = tuple(names)
        prev = _slot_names.get(h)
        _slot_names[h] = names
        if prev is not None and prev != names:
            bump_part_gen()
    _call(ship, _h.combat_set_part_poses, h, entries)
    if _h.handle_of(ship) is not None:
        from engine.appc import hull_bounds
        # Hull pieces: re-pushed only if their slots would now differ.
        hull_bounds.sync_native_pieces(ship, tuple(names) if flag else ())
    return True


def _ship_subsystem_class():
    from engine.appc.subsystems import ShipSubsystem
    return ShipSubsystem


def _slot_subsystems(ship) -> list:
    """Every subsystem of `ship` a slot may be read for: its top-level
    subsystems (hull included) and their children, depth first."""
    try:
        top = list(ship.GetSubsystems())
    except Exception:  # noqa: BLE001 - not a ship with subsystems
        return []
    out, seen = [], set()
    stack = list(reversed(top))
    while stack:
        sub = stack.pop()
        if sub is None or id(sub) in seen:
            continue
        seen.add(id(sub))
        out.append(sub)
        # A subsystem's children are its native record's (C runtime phase 2
        # Task 9). Anything else (a test's stand-in) by its dict, as before.
        if isinstance(sub, _ship_subsystem_class()):
            children = _h.subsystem_children(sub)
        else:
            children = (
                sub.__dict__.get("_children")  # owned-guard: a stand-in, no ShipSubsystem
                if hasattr(sub, "__dict__") else None)
        if children:
            stack.extend(reversed(list(children)))
    return out


def _part_slot(leaf, names, sub):
    """The index in `names` of the part articulation's live-part rule resolves
    for `sub`'s own mount, by the same calls minus the detached test (the
    table's detached bit carries that); -1 for no posable part; None when
    the resolution raised (the slot is then left stale, and resolved again
    at the next step boundary: resolve_part_slots, M8.4)."""
    from engine.appc import part_severance, physical_parents
    try:
        local = sub.GetPosition() if hasattr(sub, "GetPosition") else None
        if not isinstance(local, TGPoint3):
            return -1
        point = (local.x, local.y, local.z)
        prop = physical_parents.property_of(sub)
        if prop is not None:
            name = physical_parents.part_for_property(leaf, prop, point)
        else:
            name = part_severance.part_for_mount(leaf, point)
    except Exception:  # noqa: BLE001 - a no-fire, retried (M8.4)
        return None
    if name is None or name not in names:
        return -1
    return names.index(name)


@_main_or_queue("resolve_part_slots")
def resolve_part_slots(ship) -> None:
    """Resolve and push the part slot of every subsystem of `ship`, stamped
    with the current generation, with the pose table built from the SAME
    `posed_part_names` call (R11). Only for a ship whose leaf is already
    cached (R5); an unrigged ship has no names and pushes no slot. A table
    it cannot encode pushes nothing (`_push_pose_table`): no slot either."""
    h = _h.handle_of(ship)
    leaf = _leaf_known(ship)
    if h is None or leaf is None:
        if h is not None:       # nothing to do until a leaf is written
            _part_pending.pop(h, None)
        return
    from engine.appc import articulation
    names = articulation.posed_part_names(ship)
    if not _push_pose_table(ship, h, _posed_flag(ship), names):
        return
    if _h.handle_of(ship) != h:
        return
    # After the push: a table in a new order moved the generation, and the
    # slots below index that table.
    gen = _part_gen
    raised = False
    if names:
        sub_kind = _kind("Subsystem")
        for sub in _slot_subsystems(ship):
            sh = _slot_of(sub)
            if sh is None or (sh >> _KIND_SHIFT) != sub_kind:
                continue
            slot = _part_slot(leaf, names, sub)
            if slot is None:
                _call(sub, _h.combat_set_part_slot, sh, -1, 0)  # stale
                raised = True
            else:
                _call(sub, _h.combat_set_part_slot, sh, slot, gen)
    if raised:
        # The slot stays stale -- a posed ship's walk does not fire
        # (k1_no_fire part_stale) -- and is resolved again at the next step
        # boundary, not only at the next generation (fire control native
        # only, M8.4).
        _log_once(("part_resolution", type(ship).__name__),
                  "fire control: a %s's part resolution raised: its posed "
                  "weapons do not fire until it resolves (retried every "
                  "step)" % type(ship).__name__)
    elif _part_gen == gen:  # nothing bumped while resolving
        _resolved_gen[h] = gen
        _part_pending.pop(h, None)


def resolve_stale_part_slots(ships) -> None:
    """At a step boundary: resolve every ship of `ships` whose slots were
    resolved at an older generation (or never). Nothing to do -- no leafed
    handle maybe stale (THE PENDING SET) -- costs no scan of `ships`.
    Otherwise ONE native pass over `ships` finds the candidates
    (combat_part_stale_ships: while the generation has not moved, only the
    pending ships of the list), and each is tested here as the old Python
    scan tested every ship, in list order. A resolution that may have made a
    LATER ship stale (`_part_epoch` moved: a bump, a leaf learned, a cache
    forgotten) finds the rest again from the next index, as the old scan
    would have reached them stale. A pending handle already fresh leaves the
    set (Stage 4d Task 8, our design).

    Cost: the re-scan is from the next index, so the native passes are
    O(n^2) at worst, if EVERY resolution moved `_part_epoch`. Resolutions
    that move it are rare (a bump, a leaf learned), so fine today (final
    review m7)."""
    if _part_swept == _part_gen and not _part_pending:
        return
    seq = ships if type(ships) is list or type(ships) is tuple \
        else list(ships)
    start = 0
    while True:
        gen, epoch = _part_gen, _part_epoch
        found = _h.combat_part_stale_ships(
            seq, start, _resolved_gen, gen,
            _part_pending if _part_swept == gen else None)
        for i in found:
            ship = seq[i]
            h = _h.handle_of(ship)
            if h is not None and _resolved_gen.get(h) != _part_gen:
                resolve_part_slots(ship)
            if _part_epoch != epoch:
                start = i + 1
                break
        else:
            break
    if _part_swept == _part_gen:
        # A pending handle stamped at this generation is not stale (a leaf
        # written again over resolved slots, a polled row resolved before
        # its poll): no sweep would resolve it, so it leaves here, or the
        # set never empties and every call pays the pass above.
        gen = _part_gen
        for h in [h for h in _part_pending if _resolved_gen.get(h) == gen]:
            del _part_pending[h]
    else:
        _part_prune()


def _mount_order(ship) -> list:
    """The ship's subsystems as `part_severance.authored_mount_subsystem`
    walks them (`_mounted_subsystems`: combat._iter_subsystems order), as
    Subsystem handles; -2 for one the mirror cannot name, or whose
    GetPosition() raises (the hit hands back, and the reference raises)."""
    from engine.appc.part_severance import _mounted_subsystems
    sub_kind = _kind("Subsystem")
    out = []
    for sub, mount in _mounted_subsystems(ship, keep_raising=True):
        t = None if mount is None else _slot_of(sub)
        out.append(t if t is not None and (t >> _KIND_SHIFT) == sub_kind
                   else REF_UNREPRESENTABLE)
    return out


@_main_or_queue("push_mount_order")
def push_mount_order(ship) -> None:
    """Push the ship's mount order: a subsystem slot of the ship was written
    (OwnedMountRef) or a subsystem gained a child
    (ShipSubsystem.AddChildSubsystem). Also bumps the part-map generation:
    the subsystem attached may have come from another ship, and its slot,
    resolved against THAT ship's leaf and names, must not read fresh here.
    Its slots are re-resolved at the next step boundary."""
    h = _h.handle_of(ship)
    if h is None or (h >> _KIND_SHIFT) != _kind("Object"):
        return
    _call(ship, _h.combat_set_mount_order, h, _mount_order(ship))
    _resolved_gen.pop(h, None)
    bump_part_gen()


@_main_or_queue("push_pulse_params")
def push_pulse_params(bank) -> None:
    """A pulse weapon's projectile module, resolved by Python (ruling P6):
    module_ok, launch_speed and lifetime, cached per script in
    weapon_subsystems (cleared with the projectile module cache), and the
    module itself, which a kernel SPAWN of the cannon's carries (launch
    deferral, Task 3)."""
    if _pulse_stale:
        refresh_stale_pulse_params()
    h = _h.handle_of(bank)
    if h is None:
        return
    ok, speed, life = _pulse_params(bank)
    # Set before module_ok, the state that lets the kernel launch.
    from engine.appc import weapon_subsystems as ws
    _h.combat_set_launch_module(
        h, ws.pulse_module(ws.pulse_module_script(bank)) if ok else None)
    _call(bank, _h.combat_set_i, h, _fid("module_ok"), ok)
    if _h.handle_of(bank) is not None:
        _call(bank, _h.combat_set_f, h, _fid("launch_speed"), speed)
    if _h.handle_of(bank) is not None:
        _call(bank, _h.combat_set_f, h, _fid("lifetime"), life)


def _pulse_params(bank) -> tuple:
    from engine.appc import weapon_subsystems as ws
    return ws.pulse_module_params(ws.pulse_module_script(bank))


#: The projectile module cache was reset (mission swap) and the pulse banks
#: already built have not re-read their module yet.
_pulse_stale = False


def mark_pulse_stale() -> None:
    """weapon_subsystems._reset_projectile_module_cache ran. Nothing is
    resolved now (the SDK tree may be half reloaded); the next push, the
    next K1 entry (_refresh_stale_launches: a K1 decision reads the params,
    and Python's Fire would read the module at that moment) or
    refresh_stale_pulse_params (GameLoop.tick) re-reads every built bank,
    ammo type and torpedo property. Until then -- a reset made by Python
    run in the middle of a K1 session, THE P6 WINDOW -- every row keeps the
    launch it holds and the kernel launches from it (fire control native
    only, M8.3: the cache is out of date, the shot is not impossible: not a
    hand-back, not a no-fire)."""
    global _pulse_stale
    _pulse_stale = True


# ── The per-type launch cache (launch deferral; P6 extended to tubes) ────────
# Spec docs/superpowers/specs/2026-11-02-combat-launch-deferral-design.md
# §4.1. K1 makes a tube's launch natively only from an ammo type whose
# script's launch Python has cached (weapon_subsystems._tube_launch_cache):
# its state (cached / unresolved) and launch speed, pushed to every
# Ammo row of that script. Read when the type is loaded (push_ammo_launch:
# its creation, SetTorpedoScript, the re-read after a cache reset) through
# weapon_subsystems._resolve_projectile_module and tube_launch_params. A
# type not cached does not fire (K1LaunchWhy::Uncached, a no-fire): a
# GetLaunchSpeed that raises. Forgotten with the projectile module cache
# (mark_pulse_stale) and re-read at the next K1 entry.

def _ammo_launch(ammo) -> tuple:
    """(ammo_launch_state, ammo_launch_speed) for an ammo type: its
    script's cached launch, (0, 0.0) not cached yet, unresolved when it has
    no script (its launch then does not fire: a no-fire, M6)."""
    from engine.appc import weapon_subsystems as ws
    script = ammo.__dict__.get("_script")
    if not script:
        return (ws.LAUNCH_UNRESOLVED, 0.0)
    return ws._tube_launch_cache.get(script, (ws.LAUNCH_UNCACHED, 0.0))


def _ammo_module(ammo, state):
    """The module a cached ammo type's launches use (the one Python's launch
    of its script resolved), else None."""
    from engine.appc import weapon_subsystems as ws
    if state != ws.LAUNCH_CACHED:
        return None
    return ws._projectile_modules.get(ammo.__dict__.get("_script"))


@_main_or_queue("push_ammo_launch")
def push_ammo_launch(ammo) -> None:
    """Push the ammo type's launch (_ammo_launch) at its creation, a new
    script, a cache re-read: its script's launch is cached first
    (_cache_tube_launch), so the row is pushed cached."""
    # A type built mid-swap (_pulse_stale: the SDK tree half reloaded)
    # resolves its module now, memoizing a failed import earlier than its
    # first launch would; the next swap's reset clears it.
    if _pulse_stale:
        refresh_stale_pulse_params()    # re-pushes every type, this one too
    _cache_tube_launch(ammo.__dict__.get("_script"))
    _push_ammo_row(ammo)


def _cache_tube_launch(script) -> None:
    """Cache torpedo `script`'s launch, resolved as Python's launch resolves
    it (_resolve_projectile_module: an unimportable script is the stock
    photon, None when that fails too; it catches every import error itself,
    and tube_launch_params a raising GetLaunchSpeed, so loading never
    breaks). An uncached answer (that raise) is not stored, so the next
    re-read tries again."""
    from engine.appc import weapon_subsystems as ws
    if script and script not in ws._tube_launch_cache:
        launch = ws.tube_launch_params(ws._resolve_projectile_module(script))
        if launch[0] != ws.LAUNCH_UNCACHED:
            ws._tube_launch_cache[script] = launch
            _push_slot0_rows_of(script)


def _push_slot0_rows_of(script) -> None:
    """The cache learned `script`'s launch: every live weapon system
    template whose slot 0 names it reads it now (C runtime phase 2 Task 7:
    a template outlives a cache reset, so one left uncached by it --
    forget_rows, a session's earlier cache -- follows the cache, as each
    fresh row of it was pushed from the cache before)."""
    for h, obj in row_objects():
        if ((h >> _KIND_SHIFT) == _kind("Property")
                and _h.handle_of(obj) == h
                and _is_weapon_system_property(obj)
                and _h.property_torpedo_script(obj, 0) == script):
            _push_slot0_row(obj)


@_main_or_queue("_push_ammo_row")
def _push_ammo_row(ammo) -> None:
    """Push the ammo type's launch as cached now, resolving nothing."""
    h = _h.handle_of(ammo)
    if h is None:
        return
    state, speed = _ammo_launch(ammo)
    # The module a kernel SPAWN of this type carries (its fire-time
    # module), set before the state that lets the kernel launch.
    _h.combat_set_launch_module(h, _ammo_module(ammo, state))
    _call(ammo, _h.combat_set_i, h, _fid("ammo_launch_state"), state)
    if _h.handle_of(ammo) is not None:
        _call(ammo, _h.combat_set_f, h, _fid("ammo_launch_speed"),
              float(speed))


def _is_weapon_system_property(prop) -> bool:
    from engine.appc.properties import WeaponSystemProperty
    return isinstance(prop, WeaponSystemProperty)


def _slot0_launch(prop) -> tuple:
    """(slot0_launch_state, slot0_launch_speed, module) of a weapon system
    property: its slot-0 script's cached launch -- the script the kernel
    launches for a tube with no ammo type
    (`parent.GetProperty().GetTorpedoScript(0)`; fire control native only,
    M8.2) -- unresolved when it has none (the launch does not fire). The
    script is read from the template's record (property_torpedo_script: no
    patch of GetTorpedoScript is consulted)."""
    from engine.appc import weapon_subsystems as ws
    script = _h.property_torpedo_script(prop, 0)
    if not script:
        return (ws.LAUNCH_UNRESOLVED, 0.0, None)
    state, speed = ws._tube_launch_cache.get(script,
                                             (ws.LAUNCH_UNCACHED, 0.0))
    mod = (ws._projectile_modules.get(script)
           if state == ws.LAUNCH_CACHED else None)
    return (state, speed, mod)


@_main_or_queue("push_slot0_launch")
def push_slot0_launch(prop) -> None:
    """Resolve a weapon system property's slot-0 launch (_slot0_launch) and
    write it into the template's record, its script's launch cached first
    (_cache_tube_launch, as an ammo type's): SDK-forced Python -- the
    resolve imports the SDK projectile module. Called by the template's C
    SetTorpedoScript(0, ...) (properties_native.h) and by a cache re-read
    (refresh_pulse_params)."""
    if not _is_weapon_system_property(prop):
        return
    _cache_tube_launch(_h.property_torpedo_script(prop, 0))
    _push_slot0_row(prop)


@_main_or_queue("_push_slot0_row")
def _push_slot0_row(prop) -> None:
    """Write the property's slot-0 launch as cached now, resolving nothing."""
    h = _h.handle_of(prop)
    if h is None:
        return
    state, speed, mod = _slot0_launch(prop)
    # The module a kernel SPAWN of this launch carries, set before the
    # state that lets the kernel launch.
    _h.combat_set_launch_module(h, mod)
    # The template's own record (C runtime phase 2 Task 7 fix round 2):
    # written through its property binding, never the mirror's generic
    # setters -- the mirror's push channel, silent while it is off.
    _h.property_set_slot0(prop, state, float(speed))


def _refresh_stale_launches() -> None:
    """Every K1 entry's re-push of a stale launch cache (fire control native
    only, M8.3): the projectile-cache reset's re-read
    (refresh_stale_pulse_params), and a cannon module re-imported since its
    params were read -- `sys.modules` no longer holds the module the
    cannons' launches carry (the cannon decision imported its script
    at every shot) -- whose script is read again and pushed to every cannon
    of it. Between the staleness and this (Python run in the middle of a
    session) the kernel launches from the cache it has. Neither is a
    no-fire, and neither is counted."""
    if _pulse_stale:
        refresh_stale_pulse_params()
    from engine.appc import weapon_subsystems as ws
    modules = sys.modules
    stale = None
    for script, mod in ws._pulse_modules.items():
        if modules.get(script) is not mod:
            if stale is None:
                stale = []
            stale.append(script)
    if stale is None:
        return
    for script in stale:
        ws._pulse_modules.pop(script, None)
        ws._pulse_params_cache.pop(script, None)
    stale = set(stale)
    for h, obj in row_objects():
        if (_h.handle_of(obj) == h
                and (h >> _KIND_SHIFT) == _kind("Subsystem")
                and _weapon_kind(obj) == 6
                and ws.pulse_module_script(obj) in stale):
            push_pulse_params(obj)


# The ship row's `arriving` flag (Weapon.FireDumb's warp-in hold) is C since
# T20 slice 20-WE (native/src/host/travel_native.h push_arriving /
# arriving_flag): the read is the ship's warp slot's record, the write THE
# MAIN-THREAD RULE first (refused off it, nothing queued). This name stays as
# the alias ships_native.cc's slot write calls by name (20-I3 repoints it).
push_arriving = _h.warp_push_arriving


def refresh_stale_pulse_params() -> None:
    global _pulse_stale
    if _pulse_stale:
        _pulse_stale = False
        refresh_pulse_params()


def refresh_pulse_params() -> None:
    """Every pulse bank, ammo type and torpedo property already built
    re-reads its module -- a property template only while the game can
    still reach it (_reachable_templates)."""
    rows = row_objects()
    reachable = _reachable_templates(rows)
    for h, obj in rows:
        if _h.handle_of(obj) != h:
            continue
        k = h >> _KIND_SHIFT
        if k == _kind("Subsystem") and _weapon_kind(obj) == 6:
            push_pulse_params(obj)
        elif k == _kind("Ammo"):
            push_ammo_launch(obj)
        elif k == _kind("Property") and h in reachable:
            push_slot0_launch(obj)


def _reachable_templates(rows) -> set:
    """The handles of the property templates the game can still reach: the
    `_property` of every live subsystem row, and every template the property
    manager holds (local and global). C runtime phase 2 Task 7 fix round 3:
    a template is a native object that lives as long as Python holds it,
    and the SDK holds the last load's templates of every hardpoint script in
    that script's cached module (loadspacehelper.CreateShip reload()s it
    after ClearLocalTemplates) -- an orphan nothing can launch from. Its
    slot-0 script is not re-resolved (a re-import, and a missing-module
    announcement, for an earlier mission's ship); a reachable template
    always is. A template that becomes reachable again only through the
    manager (a later FindByName) is in the manager's set, so it is covered."""
    out = set()
    sub = _kind("Subsystem")
    fid = _fid("_property")
    for h, obj in rows:
        if (h >> _KIND_SHIFT) == sub and _h.handle_of(obj) == h:
            t = _h.combat_get_ref(h, fid)
            if t >= 0:
                out.add(t)
    import App
    mgr = getattr(App, "g_kModelPropertyManager", None)
    for store in (getattr(mgr, "_local", None), getattr(mgr, "_global", None)):
        for prop in (store or {}).values():
            t = _h.handle_of(prop)
            if t is not None:
                out.add(t)
    return out


def _push_extras(obj, h) -> None:
    flags = _flags(obj, h)
    for name, v in flags.items():
        _call(obj, _h.combat_set_i, h, _fid(name), v)
    k = h >> _KIND_SHIFT
    ai_node, condition = _ai_kinds()
    if k == ai_node or k == condition:
        return      # an AI row has no extras past its flags
    if k == _kind("Object"):
        if flags.get("is_ship_class") and _h.handle_of(obj) is not None:
            _push_pose_table(obj, h, flags["has_posed_parts"])
        # Articulation's inputs (Stage 3c Task 11): the severed parts, and
        # the player handle when this row is the player's. The leaf and the
        # pose state are the record's members (C runtime phase 2 Task 16):
        # a parked record moved into the row with them (objects_native.cc
        # unpark).
        push_art_detached(obj)
        if obj is _current_player() and _h.handle_of(obj) is not None:
            push_player()
    elif k == _kind("Subsystem"):
        # A pulse cannon's module params are pushed by _push_all AFTER the
        # fields (Stage 7b Task 2): the module is named by `_property`,
        # row-owned, which reads its row's None until its own push.
        # (A subsystem's watchers and a pulse cannon's charge watcher are
        # their records' state: C runtime phase 2 Task 10 fix round 1 and
        # Task 11, ruling T10-2. Nothing to push here.)
        pass
    elif k == _kind("Set"):
        push_set_members(obj)
        push_set_frame(obj)
    elif k == _kind("Ammo"):
        push_ammo_launch(obj)


def _push_all(obj, h) -> None:
    """What row `h` of `obj` holds that is no record member: its class
    flags (_push_extras), the handles its record's references re-derive
    from their kept referents, and a pulse cannon's launch parameters. (No
    field is pushed from a descriptor: none is left, T20 slice 20-G1.)"""
    _push_extras(obj, h)
    if _h.handle_of(obj) is not None:
        k = h >> _KIND_SHIFT
        # The AI kinds first (resolved once): an AI row looks up no other
        # kind (spec 2026-11-05 §3.2 item 3, as _push_extras).
        if k not in _ai_kinds() and k == _kind("Object"):
            # The native record's containing set (C runtime phase 2 Task 8,
            # objects_native.h): its handle re-derived from the kept set now
            # that every pending row exists (Sets first), as the deleted
            # OwnedRef's push resolved it.
            _h.object_refresh_containing_set(obj)
            # The ship's row-backed references likewise (C runtime phase 2
            # Task 13 fix round 1, ships_native.h): from their keeps.
            _h.ship_refresh_refs(obj)
        elif (h >> _KIND_SHIFT) == _kind("Subsystem"):
            # A subsystem's references (C runtime phase 2 Task 9,
            # subsystems_native.h): their handles re-derived from the kept
            # referents, as the deleted OwnedRef / OwnedRefList pushes did.
            _h.subsystem_refresh_refs(obj)
    # A pulse cannon's projectile module, read through its `_property`
    # (row-owned since Stage 7b Task 2: the row holds it only from its own
    # push above, so this runs after the fields, never in _push_extras).
    # An AI row is decided by its own kind first: it looks up no other kind
    # (Stage 5c, spec §3.2 item 3; test_ai_tree_construction_calls).
    if (_h.handle_of(obj) is not None and (h >> _KIND_SHIFT) not in _ai_kinds()
            and (h >> _KIND_SHIFT) == _kind("Subsystem")
            and _weapon_kind(obj) == 6):
        push_pulse_params(obj)


@_main_or_queue("reclassify")
def reclassify(ship) -> None:
    """`ship.__class__` changed: re-push its class flags, and re-file it in
    the set index's class buckets. No engine caller since rock-ness became
    a flag (C runtime phase 2 Task 12): a test's class swap; Task 20 deletes
    it with the bridge."""
    from engine.appc import set_index
    set_index.on_reclassified(ship)
    proximity_cache.bump()
    cls = type(ship)
    if cls not in _k2_seen_set:
        _k2_seen_set.add(cls)
        _k2_seen.append(cls)
    h = _h.handle_of(ship)
    if h is not None:
        _push_extras(ship, h)


# ── Sets, profiles and globals ───────────────────────────────────────────────

def _list_entry(obj) -> int:
    """A ship / nebula list entry: the Object handle, or -2 for an object
    the mirror cannot name (no row: a test fake, or a test's forget_rows).
    It keeps its place: the list order IS contact_index's order, which
    occlusion iterates."""
    t = _slot_of(obj)
    if t is None or (t >> _KIND_SHIFT) != _kind("Object"):
        return REF_UNREPRESENTABLE
    return t


@_main_or_queue("push_set_members")
def push_set_members(pSet) -> None:
    """Write the set's ordered ship and nebula lists, exactly
    contact_index.ships_in / nebulae_in as `_list_entry` ids, natively
    (si::write_contacts, Stage 7d spec section 2.3). The membership doors
    write them themselves on the main thread; this is a Set's registration
    and the off-main replay (set_index._defer)."""
    _h.set_index_write_contacts(pSet)


_ZERO = (0.0, 0.0, 0.0)
_UNRESOLVABLE = object()


def _resolve_frame(pSet):
    """What profile.locate resolves for any object in `pSet`, without the
    object: (system, Profile, anchor_gu, star position_gu), all floats, or
    None (unmapped, unresolvable, or a map without a profile, which
    concealment_at treats exactly like unmapped), or _UNRESOLVABLE when the
    Python lookup raised (native takes the Python path, which raises again).
    The same frames / resolve calls, in the same order, as profile.locate."""
    from engine.systems import frames, resolve
    try:
        f = frames.frame_of(pSet)
        if f is None or f.key[0] != "system":
            return None
        m = resolve.map_of(f.key[1])
        if m is None:
            return None
        star = next((b for b in m.bodies if b.orbits is None), None)
        if star is None or m.profile is None:
            return None
        anchor = tuple(float(c) for c in f.anchor_gu)
        sx, sy, sz = star.position_gu
        return f.key[1], m.profile, anchor, (float(sx), float(sy), float(sz))
    except Exception:  # noqa: BLE001 - the Python path re-raises it at use
        return _UNRESOLVABLE


def _profile_rows(prof) -> tuple:
    """(rows, full_concealment): each row (distance_gu, sensors, radiation),
    the columns the native side evaluates (profile_eval.h)."""
    return ([(float(r.distance_gu), float(r.sensors), float(r.radiation))
             for r in prof.rows],
            float(prof.full_concealment))


def _profile_handle(system: str, prof) -> int:
    """The Profile row for a system map, registered at first use. A new map
    object for the system (resolve.reset_cache) replaces the row, and every
    other set pushed naming the old row is pushed again at once: no set of a
    mapped system is left naming a dead row (-1 after the drain), which the
    native subsystems_hidden would read as "another frame" (0.0) where
    Python finds the field (Stage 5b Task 7 review, k1; our design)."""
    ent = _profiles.get(system)
    if ent is not None and ent[0] is prof:
        return ent[1]
    if ent is not None:
        del _profiles[system]
        unregister_handle(ent[1])
    return _new_profile_row(system, prof, replaced=ent is not None)


def _new_profile_row(system: str, prof, replaced: bool) -> int:
    """Register `system`'s Profile row for `prof` (REF_UNREPRESENTABLE when
    its rows cannot be represented). `replaced`: an older row of the system
    is gone (a new map object, or a row freed under it), so every set
    pushed naming the system is pushed again. Each re-push resolves its own
    frame again (a set renamed since names its new system) and finds the
    row registered here: no replace, no loop."""
    try:
        rows, full = _profile_rows(prof)
    except (TypeError, ValueError, OverflowError):
        ph = REF_UNREPRESENTABLE
    else:
        ph = _h.combat_register(_kind("Profile"))
        _h.combat_set_profile_rows(ph, rows, full)
        _profiles[system] = (prof, ph)
    if replaced:
        for other in list(_profile_sets.get(system, ())):
            push_set_frame(other)
    return ph


#: SetRow.set_frame_sys's non-system values (mirror.h kFrameOwn /
#: kFrameUnresolved).
FRAME_OWN = -1
FRAME_UNRESOLVED = -2


def _push_system_bodies(sys_id, system) -> None:
    """A mapped system's bodies onto the native travel's table
    (native/src/host/travel_native.h: the in-system warp flights'
    obstacles; C runtime phase 2 Task 15): resolve.map_of(system).bodies as
    (name, (x, y, z), radius) floats, as the deleted
    warp_flight.obstacles_for built them; [] for a system with no map.
    Pushed with every system frame push (the map index it reads is the one
    the frame is resolved from: resolve.reset_cache re-pushes both)."""
    from engine.systems import resolve
    m = resolve.map_of(system)
    bodies = [] if m is None else [
        (b.name, tuple(float(c) for c in b.position_gu), float(b.radius_gu))
        for b in m.bodies]
    _h.warp_set_system_bodies(sys_id, bodies)


def _push_row_frame(pSet, h) -> None:
    """frames.frame_of(pSet) onto its Set row (native App layer Stage
    11+12 Task A3, frames_table.h): the frame key's system as an interned
    id (FRAME_OWN for the set's own one-set frame) and its anchor_gu;
    FRAME_UNRESOLVED when frame_of raised, so every native reader refuses
    the set where the per-frame tables it replaced refused it. The raise is
    logged once per exception type and text (Track A+B fix round 1, ruling
    AB-3): the outcome is kept, the error is not swallowed silently."""
    try:
        f = _frames().frame_of(pSet)
        if f.key[0] == "system":
            sys_id = _h.frame_system_id(f.key[1])
            anchor = tuple(float(c) for c in f.anchor_gu)
            _push_system_bodies(sys_id, f.key[1])
        else:
            sys_id, anchor = FRAME_OWN, _ZERO
    except Exception as e:  # noqa: BLE001 - the readers refuse the set (frames)
        sys_id, anchor = FRAME_UNRESOLVED, _ZERO
        _log_once(("frame_of_raised", type(e).__name__, str(e)),
                  lambda: "frames.frame_of raised for a set (%s: %s): its "
                  "row frame is unresolved, so every native frames reader "
                  "refuses the set (the feeds count a `frames` skip, "
                  "collisions native_collisions.frame_skips)"
                  % (type(e).__name__, e))
    _call(pSet, _h.combat_set_system_frame, h, sys_id, anchor)
    # Its set-manager membership (set_in_manager), for a row made while the
    # set is already in the manager; the manager's own doors keep it after
    # (set_index.push_set_order).
    _h.set_index_member_push(pSet)


@_main_or_queue("push_set_frame")
def push_set_frame(pSet) -> None:
    """Push the set's frame onto its row: frames.frame_of (every set,
    _push_row_frame) and the RESOLVED profile frame. Called whenever an
    input of frames.frame_of changes: SetClass.SetName,
    region_hooks.mark_mapped, a Set's registration, and resolve.reset_cache
    (repush_set_frames)."""
    h = _slot_of(pSet)
    if h is None:
        return
    _push_row_frame(pSet, h)
    found = _resolve_frame(pSet)
    if found is None:
        _call(pSet, _h.combat_set_frame, h, REF_NONE, _ZERO, _ZERO)
        return
    if found is _UNRESOLVABLE:
        _call(pSet, _h.combat_set_frame, h, REF_UNREPRESENTABLE, _ZERO, _ZERO)
        return
    system, prof, anchor, star = found
    ph = _profile_handle(system, prof)
    try:
        _h.combat_set_frame(h, ph, anchor, star)
    except ValueError:
        if not (ph >= 0 and _live(h)):
            raise           # the set's own handle is stale (Stage 3e)
        # The profile row is the stale one (freed under it): a replace,
        # every other set of the system pushed again too.
        _profiles.pop(system, None)
        ph = _new_profile_row(system, prof, replaced=True)
        _h.combat_set_frame(h, ph, anchor, star)
    sets = _profile_sets.get(system)
    if sets is None:
        sets = _profile_sets[system] = weakref.WeakSet()
    sets.add(pSet)


def repush_set_frames() -> None:
    """Every live Set row's frame pushed again (resolve.reset_cache: the
    map index a frame is resolved from was dropped). Nothing before
    configure() (no rows yet: each is pushed at its registration)."""
    if not available():
        return
    set_kind = _kind("Set")
    for h, pSet in _h.combat_row_objects():
        if (h >> _KIND_SHIFT) == set_kind:
            push_set_frame(pSet)


_SENSOR_DIALS = ("sensorless_range_gu", "cloak_bubble_cap_gu",
                 "overboost_threshold", "min_blocker_radius_gu",
                 # sensor_media's identity thresholds (Stage 5b B9: the
                 # native subsystems_hidden reads them).
                 "field_unknown_threshold", "nebula_unknown_threshold")
_CONSTANTS = ("CONCEAL_K", "LOCK_BREAK_T", "HYSTERESIS",
              "PROFILE_CONCEALMENT_CAP", "CLOAK_RANGE_FACTOR",
              "CLOAK_DETECTION_BASE_GU")


# engine/appc/tractor.py's force constants, pushed by their own names.
_TRACTOR_CONSTANTS = (
    "TRACTOR_REFERENCE_MASS", "TRACTOR_REFERENCE_SPEED_GUPS",
    "TRACTOR_MAX_SPEED_GUPS", "TRACTOR_FALLBACK_MASS",
    "TRACTOR_TOW_DRAG_FRACTION", "TRACTOR_DOCK_GENTLE_FRACTION",
    "TRACTOR_STANDOFF_MARGIN_GU")


# Native Global key -> weapon_subsystems module constant (K1 geometry).
_WEAPON_CONSTANTS = (
    ("TORPEDO_CONE_HALF_ANGLE", "_TORPEDO_CONE_HALF_ANGLE"),
    ("PULSE_RANGE_GATE_SECONDS", "_PULSE_RANGE_GATE_SECONDS"),
    ("PHASER_MAX_RANGE_GU", "PHASER_MAX_RANGE_GU"),   # K1's pump range gate
)


def _globals() -> dict:
    """Every global can_detect reads, by Python name, from the Python's own
    values: the constants too, so no number is re-typed in C++."""
    import engine.dev_mode as dev_mode
    from engine import dev_nebula_dials
    from engine.appc import sensor_detection as sd
    from engine.appc import sensor_dials
    from engine.appc import sensor_occlusion as occ
    g = {name: sensor_dials.get(name) for name in _SENSOR_DIALS}
    g["conceal_cap"] = float(dev_nebula_dials.conceal_cap())
    g["dev_mode"] = 1 if dev_mode.is_enabled() else 0
    g["occ_enabled"] = 1 if occ.enabled() else 0
    g["enhanced_sensor_contest"] = 1 if sd.ENHANCED_SENSOR_CONTEST else 0
    for name in _CONSTANTS:
        g[name] = float(getattr(sd, name))
    from engine.appc import weapon_subsystems as ws
    for key, attr in _WEAPON_CONSTANTS:
        g[key] = float(getattr(ws, attr))
    for i, scale in enumerate(ws.PULSE_COST_SCALE_BY_POWER_SETTING):
        g["PULSE_COST_SCALE_%d" % i] = float(scale)
    # A cannon's native launch (launch deferral, Task 3): GetDamageScale.
    for i, scale in enumerate(ws.PULSE_DAMAGE_SCALE_BY_POWER_SETTING):
        g["PULSE_DAMAGE_SCALE_%d" % i] = float(scale)
    # K2: the dwell flush threshold and the shield ellipsoid scale.
    from engine.appc import combat
    g["BEAM_DWELL_FLUSH_S"] = float(ws.BEAM_DWELL_FLUSH_S)
    g["SHIELD_ELLIPSOID_AXIS_SCALE"] = float(combat.SHIELD_ELLIPSOID_AXIS_SCALE)
    # K3: the guidance lead term.
    from engine.appc import projectiles
    g["LEAD_ACCEL_K"] = float(projectiles._LEAD_ACCEL_K)
    # K1's 0.33 s timer gate: a class constant of WeaponSystem.
    g["FIRE_TIMER_THRESHOLD"] = float(ws.FIRE_TIMER_THRESHOLD)
    # K1's beam edge: the lit bank's beam-on countdown (combat fire events).
    g["BEAM_ON_DELAY_S"] = float(ws.BEAM_ON_DELAY_S)
    # K0: the phaser drain by power level, read at use (a module constant a
    # test may patch). Three entries, 0.0 past the table's end, and its
    # length: the kernel answers only the indices Python's table would.
    table = ws.PHASER_DISCHARGE_BY_POWER_LEVEL
    for i in range(3):
        g["PHASER_DISCHARGE_%d" % i] = (float(table[i]) if i < len(table)
                                        else 0.0)
    g["PHASER_DISCHARGE_LEN"] = len(table)
    # Tractors native (fire control native only, R7): the force constants
    # and K1's engage range, each read from its one Python home.
    from engine.appc import tractor
    for name in _TRACTOR_CONSTANTS:
        g[name] = float(getattr(tractor, name))
    g["TRACTOR_EPS"] = float(tractor._EPS)
    g["TRACTOR_MAX_RANGE_GU"] = float(ws.TRACTOR_MAX_RANGE_GU)
    # The native shield piece's 0.5 s cadence (phase 6 A1, Task 3).
    from engine.appc import subsystems
    g["SHIELD_CHARGE_PERIOD_S"] = float(subsystems.SHIELD_CHARGE_PERIOD_S)
    # The native power piece's 1.0 s interval (phase 6 A1, Task 4).
    g["POWER_INTERVAL"] = float(subsystems.PowerSubsystem.POWER_INTERVAL)
    # The native cloak piece's starvation threshold (phase 6 A1, Task 5).
    g["MIN_RESERVE_TO_HOLD_CLOAK"] = float(
        subsystems.CloakingSubsystem.MIN_RESERVE_TO_HOLD_CLOAK)
    # Articulation's state inputs (Stage 3c Task 11): the player, the dev
    # override and the alert levels state_for compares against.
    g["player_handle"] = _player_handle()
    g["art_dev_override"] = _h.art_dev_override_code()
    from engine.appc.ships import ShipClass
    g["RED_ALERT"] = int(ShipClass.RED_ALERT)
    g["YELLOW_ALERT"] = int(ShipClass.YELLOW_ALERT)
    return g


# ── far_tier's field inputs (Stage 5b Task 6, spec B9 / plan P1) ───────────
#
# The native subsystems_hidden (host_bindings.cc `fieldstr`) reads far_tier's
# tile sources and its one-system belt cache from copies far_tier pushes at
# every writer (_push_sources, reset, _fill_belt). Each push keeps the very
# list object; the native side compares it with far_tier's live attribute at
# the call, so an assignment that skipped a writer is seen as stale and
# answered by the Python (counted). Not mirror state: pushed whether or not
# the mirror is live. The callers swallow a failure (far_tier). Our design.

def push_field_tiles(tiles) -> None:
    """far_tier._tiles changed: the list, or None for its _UNSET."""
    if _h is not None:
        _h.combat_field_push_tiles(tiles)


def push_field_belt(system: str, sources) -> None:
    """far_tier._belt_cache[system] was filled with `sources`. The system's
    Profile handle (its set rows' `profile`) goes with it, REF_NONE while
    no set of the system has resolved one."""
    if _h is not None:
        ent = _profiles.get(system)
        _h.combat_field_push_belt(system, REF_NONE if ent is None else ent[1],
                                  sources)


def clear_field() -> None:
    """far_tier.reset: no tiles (_UNSET) and no belt."""
    if _h is not None:
        _h.combat_field_clear()


@_main_or_queue("push_globals")
def push_globals() -> None:
    """Push every dial, flag and constant. Called by each writer of a dial
    (sensor_dials, dev_nebula_dials, sensor_occlusion) and by configure().
    Nothing before the first configure(): `_globals()` cannot run inside
    `import App` (platform: a circular import), and configure() pushes
    them all."""
    if _enabled is True:
        _h.combat_set_globals(_globals())


# ── Articulation's inputs, by value (native App layer Stage 3c, Task 11) ────
# Spec docs/superpowers/specs/2026-11-14-native-app-stage3c-motion-design.md
# §6.2 (our design). Everything the native articulation step will read is
# pushed at the edge where it changes, never polled per tick:
#   * each leaf's RIG, pushed by value by the rig store itself (C runtime
#     phase 2 Task 16: articulation_native.h THE RIG STORE) at every change
#     and every pose-shaping setter of a template it holds;
#   * a ship's has-target bit and alert level (owned since Stage 7c:
#     ShipClass._target's OwnedTargetRef writes has_target with its
#     ship_target, `_alert_level` is an OwnedScalar keyed alert_level);
#   * the player (push_player): Game.SetPlayer on the current game, a switch
#     of the current game, and the player's row registering;
#   * the dev override (articulation_native.h: C's, with the globals);
#   * a ship's leaf (the record's member: articulation_native.h) and its
#     severed parts (push_art_detached, from part_severance).
# The warp flag is mirrored already (_warp_engine_subsystem / _warp_state).


class _ArtOwner:
    """The weakly referenceable owner of a queued global articulation push
    (the player) made off the main thread."""


_ART = _ArtOwner()


def _current_player():
    """The current game's player, the one the native articulation step's
    player rule reads (as the deleted Python ``_is_player`` did; frozen in
    tests/helpers/oracle_articulation.py), from the field (an overridden
    GetPlayer is not read: the Appc contract)."""
    from engine.core import game
    g = game._current_game
    return None if g is None else getattr(g, "_player", None)


def _player_handle() -> int:
    """The player's Object row handle, -1 for no player, or for one with no
    Object row (a test fake, or a test's forget_rows: since Stage 3e deleted
    _drop, a live player never loses its row, so no push is owed for it)."""
    p = _current_player()
    if p is None:
        return -1
    h = _h.handle_of(p) if hasattr(p, "__dict__") else None
    if type(h) is not int or (h >> _KIND_SHIFT) != _kind("Object"):
        return -1
    return h


def push_player() -> None:
    """The current game's player changed (Game.SetPlayer on it, a switch
    of the current game) or its row registered: push its handle."""
    if _enabled is not True:
        return
    if _off_main():
        _queue_push(_ART, _push_player_queued, None, "player")
        return
    _h.combat_set_player(_player_handle())


def _push_player_queued(_owner, _arg) -> None:
    push_player()


def push_art_detached(ship) -> None:
    """`ship`'s severed part names (part_severance: `_parts_detached`,
    None or a set of names) into its Object row: sever and reset_ship call
    this after each change."""
    h = _h.handle_of(ship)
    if h is None or (h >> _KIND_SHIFT) != _kind("Object"):
        return
    if _off_main():
        _queue_push(ship, _push_art_detached_queued, None, "art_detached")
        return
    names = ship.__dict__.get("_parts_detached") or ()
    try:
        names = [str(n) for n in names]
    except TypeError:
        names = []
    _call(ship, _h.combat_set_art_detached, h, names)


def _push_art_detached_queued(ship, _arg) -> None:
    push_art_detached(ship)


# ── The articulation step's state (Stage 3c Tasks 12-13; mirror.h
# ArtShipState). The ship's record's members (C runtime phase 2 Task 16):
# art_poses / art_transitions are the readers' path. The C++ step writes the row and
# nothing copies it back; after each set's walk the driver does the Python
# left over (art_after_step, the render push; native_subsystems).

def art_after_step(ship, h, flipped: bool) -> None:
    """What push_posed_parts did after Python's tick for a ship whose pose
    moved (natively since Stage 3c Task 12), less what C++ derived itself
    (the flag and the table), run after the set's walk (spec 6.4): the
    table's names recorded for a ship whose leaf is known (never changed by
    a step, so only when not recorded yet), and on a flag flip the hull
    pieces re-synced against the new table (hull_bounds.sync_native_pieces).
    Nothing for a ship whose row is no longer `h` (an earlier ship's
    after-walk Python ran a test's forget_rows): there is no table to index
    or push to."""
    if _h.handle_of(ship) != h:
        return
    if _leaf_known(ship) is not None and h not in _slot_names:
        _slot_names[h] = tuple(_pose_names(ship))
    if flipped:
        from engine.appc import hull_bounds
        hull_bounds.sync_native_pieces(
            ship, tuple(_pose_names(ship)) if _posed_flag(ship) else ())


# ── K3: the torpedo table ────────────────────────────────────────────────────
# One native row per in-flight torpedo, in projectiles._active order
# (torpedo_table.h). THE SYNC IS C (C runtime phase 2 Task 11 fix round 1;
# native/src/host/torpedoes_native.h THE REGISTRY): `_active`'s mutators add
# a row at append and drop one at remove/pop; every other list mutation
# marks the table dirty (torpedo_table_mark_dirty). A dirty table KEEPS its
# rows; torpedo_table_rebuild reorders them into list order before K3 or
# the feed reads it (torpedo_table_current). Only reset and forget_rows
# empty it (torpedo_table_clear), parking the rows' values first. Rows are
# made only while the mirror is live (`_enabled is True`), so a torpedo has
# `_k3_row` only while its row is pushed. The row IS the torpedo's record
# while it has one (torpedoes_native.h); a row-less torpedo's record is
# parked on its native base. A row whose referent has a stale handle is
# refused (_StaleReferent, once: the torpedo stays row-less until the table
# is cleared). What stays here is name bindings and the visual record's
# Python (texture resolution).

_StaleReferent = _h.TorpedoStaleReferent
torpedo_table_mark_dirty = _h.torpedo_table_mark_dirty
torpedo_table_clear = _h.torpedo_table_clear
torpedo_table_rebuild = _h.torpedo_table_rebuild
_k3_table_current = _h.torpedo_table_current


# The visual record of a torpedo no Create*Model ran on: what
# _torp_visual_record makes of Torpedo.__init__'s defaults (no textures, so
# _resolve_game_texture's "" with no path lookup; every colour None, so
# _color_tuple's white; every size 0), set by Torpedo.__init__ as its
# `_vis_native` so every torpedo has a record from birth (pushed at row-add;
# Create*Model replaces it). Pinned against _torp_visual_record by
# tests/host/test_native_torpedo_feed.py.
_WHITE = (1.0, 1.0, 1.0, 1.0)
DEFAULT_TORPEDO_VISUAL = (
    "", "", "", _WHITE, _WHITE, _WHITE, _WHITE, _WHITE,
    0.0, 0.0, 0.0, 0.0, 0.0, 0, 0.0, 0.0,
    False, 0.0, 0.0, 0.0)


def _color_tuple(color):
    """TGColorA → (r, g, b, a) tuple, or white when None."""
    if color is None:
        return (1.0, 1.0, 1.0, 1.0)
    # TGColorA in our shim has GetRed/Green/Blue/Alpha or r/g/b/a attrs.
    for attr_set in (("r", "g", "b", "a"),
                     ("GetRed", "GetGreen", "GetBlue", "GetAlpha")):
        try:
            vals = []
            for a in attr_set:
                v = getattr(color, a)
                vals.append(v() if callable(v) else v)
            return tuple(float(v) for v in vals)
        except Exception:
            continue
    return (1.0, 1.0, 1.0, 1.0)


def _resolve_game_texture(path: str) -> str:
    """SDK projectile scripts reference textures by 'data/Textures/...' which
    in BC means relative-to-game-root.  Absolutise against the configured
    game root (engine.paths.game_asset, read at use) so the renderer's
    ifstream resolves regardless of where the BC install actually lives."""
    if not path:
        return ""
    from engine import paths
    return str(paths.game_asset(path))


def _torp_visual_record(t):
    """The static visual record of `t` (`_vis_native`; the 21-tuple
    `combat_torp_set_visual` takes, minus `_id`): everything the native
    torpedo feed (torpedo_feed.h) draws from a torpedo that is not per-frame
    state, colours UNDIMMED (the feed dims them by TORPEDO_BRIGHTNESS),
    textures resolved now. Raises whatever those reads raise."""
    return (
        _resolve_game_texture(t._core_texture),
        _resolve_game_texture(t._glow_texture),
        _resolve_game_texture(t._flares_texture),
        _color_tuple(t._core_color),
        _color_tuple(t._glow_color),
        _color_tuple(t._flares_color),
        _color_tuple(t._shell_color),
        _color_tuple(t._bolt_core_color),
        t._core_size_a, t._core_size_b,
        t._glow_size_a, t._glow_size_b, t._glow_size_c,
        t._num_flares, t._flares_size_a, t._flares_size_b,
        # (id slots in here)
        bool(t._is_disruptor), float(t._bolt_length),
        float(t._bolt_width),
        max(t._glow_size_a, t._glow_size_b),
    )


def torpedo_visual_changed(t) -> None:
    """`CreateTorpedoModel` / `CreateDisruptorModel` ran: cache the static
    visual record on `t` (`_vis_native`, _torp_visual_record; textures
    resolved now, a recorded departure: at creation, not per frame) and push
    it if the torpedo already has a row. Cached whatever the mirror, so a
    mirror made live with the torpedo in flight still finds it (controller
    ruling, Task 2 review). A torpedo created BEFORE its row exists (the SDK
    order: model, then `register`) is pushed by the C row-add (torpedoes_native
    .h THE REGISTRY) and at every rebuild. Before any model the record is DEFAULT_TORPEDO_VISUAL
    (set by Torpedo.__init__)."""
    d = t.__dict__
    d.pop("_vis_native", None)
    try:
        d["_vis_native"] = _torp_visual_record(t)
    except Exception:
        pass            # unreadable: no record; the push below clears the row's
    _h.torpedo_row_push_visual(t)


# ── Dispatch (engine/appc/sensor_detection.py, sensor_occlusion.py) ──────────

_object_kind = None
_App = None


def slot(obj):
    """`obj`'s Object row handle, or None: not registered (a test fake, a
    plain object, None) or a row of another kind. The caller then takes the
    Python path. A stale handle is returned; the kernel's ValueError on it
    sends the call to the Python too."""
    global _object_kind
    h = _h.handle_of(obj)
    if h is None:
        return None
    if _object_kind is None:
        _object_kind = _kind("Object")
    return h if (h >> _KIND_SHIFT) == _object_kind else None


def now() -> float:
    """The nebula drift clock (the sensor entries read the same value in C,
    native/src/host/sensor_queries.h drift_now):
    App.g_kTimerManager.GetGameTime(), or 0.0 when that fails. The shim's
    TGTimerManager has no GetGameTime, so this is 0.0 today -- NOT the
    occlusion cache's clock (the Utopia game time).
    The getattr default spares the native path a raised AttributeError per
    call; the value is the same."""
    global _App
    try:
        if _App is None:
            import App
            _App = App
        get = getattr(_App.g_kTimerManager, "GetGameTime", None)
        if get is None:
            return 0.0
        return float(get())
    except Exception:
        return 0.0


# ── The compute timers (kernels off the lock, Task 1) ──────────────────────
#
# The binding times exactly each kernel's compute call (ComputeSpan in
# host_bindings.cc: K0-K3's next(), K3's apply_hits, K4's k4_eligible) into
# one accumulator per kernel; combat_compute_take(k) reads and zeroes it.
# K0-K3 compute with the GIL released (THE GIL RELEASE there: kernels off
# the lock, Task 3). Each driver takes its kernel's once a session (K3: once
# more after its hits; K4: once a call) and reports it to the frame
# profiler as `k<k>.compute`, a child of the scope the session ran in. That
# scope is the kernel's home row (_COMPUTE_HOME) in the tick's own step; a
# session run under any other scope -- K1's AI-started system sessions
# (StartFiring inside gl.ai), or one started by an effect delivered in
# sim.effects -- reports as `k<k>.compute@<scope>`, so no row is ever
# recorded under two parents (frame_profiler.record) and each reads at most
# its parent. The take runs whether the profiler is on or not, so the
# accumulator never carries a session's time into another.
#
# K1 sessions nest (a handler a record runs may start one): a session's own
# compute is what the accumulator gained while it was the innermost one, so
# entering a nested session first banks the accumulator into the enclosing
# session's tally (_k1_compute: [scope, ms, calls] per open session).
# K0, K2 and K3 refuse to nest, and their accumulators are their own.

_COMPUTE_HOME = ("sim.weapons", "cb.held_weapons", "cb.phasers",
                 "cb.projectiles", "cb.eligibility")
_k1_compute: list = []
# The first Stage 11+12 site's timer (host_bindings.cc compute_kernel: 7,
# the defensive cloak): it and every later one (_prof.COMPUTE_ROWS) are
# drained by reset(); kernel M's (5) and the subsystem walk's (6) by their
# drivers' resets.
_STAGE1112_TIMERS = 7

# The environment stages' timers (native App layer Stage 11+12 Task B1):
# compute_kernel's index -> the profiler scope the stage runs under in the
# host (GameLoop.tick's gl.cloak / gl.warp_states, the motion stage's
# motion.tractors; the host runs the nebula and radiation stages straight
# under the frame's "sim" phase). The row is _prof.COMPUTE_ROWS[k].
TIMER_CLOAK, TIMER_WARP_STATES, TIMER_NEBULA, TIMER_RADIATION, \
    TIMER_TRACTORS = range(7, 12)
# The collision step's released segments (Stage 11+12 Task C1: begin and
# each next()), under host_loop's sim.collisions (its driver is
# native_collisions.tick, which takes once per stage call).
TIMER_COLLISIONS = 12
# The proximity pass's released reports (Stage 11+12 Task B3), under
# GameLoop.tick's gl.proximity (its driver is loop._proximity_pass).
TIMER_PROX_REPORT = 13
_SITE_HOME = {TIMER_CLOAK: "gl.cloak", TIMER_WARP_STATES: "gl.warp_states",
              TIMER_NEBULA: "sim", TIMER_RADIATION: "sim",
              TIMER_TRACTORS: "motion.tractors",
              TIMER_COLLISIONS: "sim.collisions",
              TIMER_PROX_REPORT: "gl.proximity"}


def site_compute_taken(k: int) -> None:
    """An environment stage's binding call is over (or raised): its
    released compute, timer `k`, to the profiler as `<row>` under the
    stage's home scope (else `<row>@<scope>`), as kernel M reports
    motion.kernel. The take runs whether the profiler is on or not, so the
    accumulator never carries one call's time into another's report."""
    ms, n = _h.combat_compute_take(k)
    if n and _prof._enabled:
        where = _prof.open_scope()
        row = _prof.COMPUTE_ROWS[k]
        _prof.record(row if where == _SITE_HOME[k]
                     else "%s@%s" % (row, where), ms, n)


def _compute_record(k, where, ms, n) -> None:
    """Report kernel `k`'s compute (`n` calls, `ms`) run under `where`."""
    if n and _prof._enabled:
        if where == _COMPUTE_HOME[k]:
            _prof.record("k%d.compute" % k, ms, n)
        else:
            _prof.record("k%d.compute@%s" % (k, where), ms, n)


def _compute_taken(k) -> None:
    """A K0/K2/K3 session or a K4 call is over: its compute, to the scope
    open around it."""
    ms, n = _h.combat_compute_take(k)
    _compute_record(k, _prof.open_scope(), ms, n)


def _k1_compute_enter() -> None:
    """A K1 session starts: bank what the enclosing one computed so far.
    The C session (host_bindings.cc, k1session; Stage 5b Task 2) does this
    in place and calls it (and _k1_compute_exit) only when `_k1_compute`
    is not an exact list."""
    if _k1_compute:
        ms, n = _h.combat_compute_take(1)
        top = _k1_compute[-1]
        top[1] += ms
        top[2] += n
    _k1_compute.append([_prof.open_scope(), 0.0, 0])


def _k1_compute_exit() -> None:
    """A K1 session ends: its own compute, to the scope it started in."""
    ms, n = _h.combat_compute_take(1)
    if not _k1_compute:         # reset() mid-session (tests)
        return
    where, ms0, n0 = _k1_compute.pop()
    _compute_record(1, where, ms0 + ms, n0 + n)


# ── K1: the native fire-control kernel's driver (phase 1b) ─────────────────
#
# native/src/combat/include/dauntless/combat/k1_fire_control.h is the
# contract, and the kernel fire control's one copy of its rules (fire
# control native only, M3): it walks the held-weapon pump and each weapon
# system's update over the mirror and runs a session WHOLE in one
# combat_k1_next(), whose one record is DONE. Its writes are made in the
# rows only (native App layer Stage 3b: the rows own every field K1 writes)
# and the binding appends its queue entries. No Python runs inside a
# session. Whatever the
# mirror cannot answer does not fire that tick (k1_fire_control.h, NO FIRE),
# counted in k1_no_fire and logged once per why.

_k1_kind_ids = None
_ws = None
_step_memo = None


def _k1_kinds() -> tuple:
    global _k1_kind_ids
    if _k1_kind_ids is None:
        _k1_kind_ids = (_h.combat_k1_kinds()["DONE"],)
    return _k1_kind_ids


def _k1_clocks() -> tuple:
    """(now, use_memo, drift_now) for begin_*: the weapons' Utopia game time
    (also can_detect's occlusion clock), step_memo.active() and the nebula
    drift clock (native_combat.now(); a 1a finding: not the same clock)."""
    global _ws, _step_memo
    if _ws is None:
        from engine.appc import weapon_subsystems
        from engine.core import step_memo
        _ws, _step_memo = weapon_subsystems, step_memo
    return _ws._game_time(), _step_memo.active(), now()


class _K1Walk:
    """A kernel session's pin set: handle -> object, holding every object a
    queue entry names alive until the queue holds it (k1_fire_control.h,
    PINNING; the bindings resolve them through the applier context's
    `live`). Since Stage 3b no weapon write reaches Python: the row owns
    every weapon field the kernels write (spec 2026-11-13 §3), so the walk
    offset object, its materialisation and the system pinning that served
    the write-back are gone; since Stage 3d no damage write reaches Python
    either. K2 and K3 use it too (_K2Walk); `result` is a K1 session's
    (combat_k1_result)."""

    __slots__ = ("pins", "result")

    def __init__(self) -> None:
        self.pins = {}
        self.result = 0

    def pin(self, obj) -> None:
        h = _h.handle_of(obj)
        if h is not None:
            self.pins[h] = obj

    def live(self, h):
        """The object `h` names, as obj(), or None when it names no pinned
        or live object (a row freed since)."""
        if h == REF_NONE:
            return None
        o = self.pins.get(h)
        if o is None:
            o = _h.combat_row_object(h)
            if o is None or _h.handle_of(o) != h:
                return None
            self.pins[h] = o
        return o

    def obj(self, h):
        """The object a record or write names: None for -1."""
        o = self.live(h)
        if o is None and h != REF_NONE:
            raise RuntimeError(
                "combat K1: handle %#x names no pinned or live object" % h)
        return o


# ── The queue entries' resolver (native/src/host/combat_write_apply.h) ────
#
# Since Stage 3b (spec 2026-11-13 §3.2) the kernels K0, K1 and K2 deliver no
# write to Python, and since Stage 3d (spec 2026-11-14 §4.1) neither does the
# native damage chain: the rows own every value it writes. What the binding
# still needs from Python is the objects the queue entries hold from
# emission, resolved from handles through the context below.

def _applier_context(walk) -> tuple:
    """combat_set_applier's context for a session walking with `walk`:
    (pins, None). The binding resolves a handle through the walk's pins,
    then the row object table (None names it; pinning what it finds), as
    `walk.live` does."""
    return (walk.pins, None)


def run_k1(dt, system=None) -> int:
    """Run the kernel's top session (begun by k1_pump, k1_system,
    k1_tractor_start or THE SDK ROUTES) whole: its writes are made in the
    row only (Stage 3b: the row owns every field it writes) and its queue
    entries appended, their operands resolved through the session's applier
    context ((pins, None): the row object table; the previous context --
    an outer session's -- is restored at the end). `system`, a system
    session's, is pinned. Returns the session's result (combat_k1_result:
    a Fire session's). The kernel's no-fire whys counted for the first time
    are logged, one line each.

    THE EFFECT QUEUE (spec 2026-11-02-combat-fire-events §4.1, ruling F3):
    begun while nothing defers (StartFiring from gl.ai, from a delivered
    event's handler), the session opens its own deferral
    (effect_queue.session's, replicated in C) and delivers everything it
    produced at its end, in emission order; inside the tick's scope (or an
    enclosing session) that one delivers.

    On any exception the session is abandoned (the kernel undoes what it
    wrote) and the exception re-raised.

    The body is C since Stage 5b Task 2 (host_bindings.cc, namespace
    k1session; spec 2026-11-16-native-app-stage5b-fire-design.md B4): the
    compute timers (_k1_compute), the deferral and the run in one call, the
    module state read in place, Python called only when there is work. Its
    frozen Python is tests/helpers/start_firing_oracle.py."""
    return _h.combat_k1_session_run(dt, system)


def _run_k1(system) -> int:
    """run_k1's body (C since Stage 5b Task 2): the session run whole for
    `system`, opening its own compute row and deferral as run_k1 does.
    Nothing in the engine calls it any more; kept as the name the frozen
    oracle (tests/helpers/start_firing_oracle.py) installs over."""
    return _h.combat_k1_session_run(0.0, system)


def _k1_entry(ships) -> tuple:
    """Every K1 session's start: the drain point (ruling R2), a stale
    launch cache re-pushed (M8.3: a mission swap's reset, a re-imported
    cannon module), and every part slot the walk reads fresh (a step
    boundary: hits, deaths and damage may have bumped the generation; a
    resolution that raised is retried, M8.4). Returns the clocks. A call
    before configure() fails loudly. C since Stage 5b Task 2: each step is
    called only when it has work (drain, _refresh_stale_launches,
    resolve_stale_part_slots), the clocks are _k1_clocks' replicas."""
    return _h.combat_k1_session_entry(ships)


def k1_pump(ships, dt) -> None:
    """host_loop._pump_held_weapons(ships, dt): one native session (fire
    control native only, M3). `ships` is a list; a ship with no Object row
    is passed as -1 and does not fire (k1_no_fire unslotted_ship)."""
    t, use_memo, drift = _k1_entry(ships)   # live before reading slots
    # Each ship's slot(ship), REF_NONE for None, read in C (the K2 read:
    # combat_k2_scan_rows, the same dict entry, kind test and refusals, at
    # the same moment; Stage 4d Task 8).
    _h.combat_k1_begin_pump(_k2_ship_handles(ships), dt, t, use_memo, drift)
    run_k1(dt)


def k1_system(system, dt) -> None:
    """WeaponSystem.StartFiring's immediate update (dt 0) as one native
    session. A system with no Subsystem row does not fire (k1_no_fire
    no_row, logged once). The session walk reads the parent ship's part
    slots and, aiming at a posed target's offset, the target's: those ships
    are resolved at the entry when the slots are stale. C since Stage 5b
    Task 2 (run_k1's docstring)."""
    return _h.combat_k1_session_system(system, dt)


def k1_tractor_start(system, target, offset) -> None:
    """TractorBeamSystem.StartFiring after its gates (fire control native
    only, M4; k1_fire_control.h, THE TRACTOR WALK): the engage intent is
    recorded first (`_add_target`, `_fire_held`, `_held_target`,
    `_held_offset`, each by its own descriptor), before the engage-range
    check -- so the pump re-acquires when the geometry allows -- and the
    engage itself is a native system session: the range check, the engage
    at `offset`, the firing edge's event (an effect-queue entry, ruling
    R8). Every write the kernel writes lands in the rows (a projector's
    `_firing`). A system with no mirror row engages nothing (k1_no_fire
    tractor_row, logged once). C since Stage 5b Task 2 (run_k1's
    docstring)."""
    return _h.combat_k1_session_tractor(system, target, offset)


# ── THE SDK ROUTES (k1_fire_control.h; fire control native only, M8.1,
# M8.6): the SDK's own Weapon.FireDumb, Fire and CanFire as the native rule.

def _sdk_leaf(weapon, kinds):
    """`weapon`'s Subsystem handle for its SDK call: a live row of a leaf
    kind in `kinds`. Else None, a no-fire (k1_no_fire no_row, logged once):
    fire control has no other copy (M3). Raises before configure()
    (_require_live)."""
    _require_live()
    h = _h.handle_of(weapon)
    if h is None or (h >> _KIND_SHIFT) != _kind("Subsystem") \
            or _weapon_kind_of_class(type(weapon)) not in kinds:
        _k1_no_fire("no_row", "a weapon with no mirror row")
        return None
    return h


def _weapon_ship(weapon):
    ship = weapon._climb_to_ship() if hasattr(weapon, "_climb_to_ship") \
        else None
    return [] if ship is None else [ship]


def k1_dumb_fire(tube) -> None:
    """Weapon.FireDumb(0, 1) as a one-tube native session (M8.1): the
    kernel's dumb fire -- the warp-in hold, the tube's Fire decision with
    no target, the launch logged with its SPAWN. A weapon that is not a
    torpedo tube (the SDK dumb-fires tubes only) is, past the same warp-in
    hold, its own Fire(None, None): native for every fire-control kind, and
    a Weapon subclass that never implemented Fire still raises
    NotImplementedError (loud)."""
    if _weapon_kind_of_class(type(tube)) != 8:
        from engine.appc import weapon_subsystems as ws
        if not ws._dewarp_blocks_fire(tube):    # the warp-in hold, as a tube's
            tube.Fire(target=None, offset=None)
        return
    h = _sdk_leaf(tube, (8,))
    if h is None:
        return
    t, use_memo, drift = _k1_entry(_weapon_ship(tube))
    _h.combat_k1_begin_dumb(h, t, use_memo, drift)
    run_k1(0.0)


def k1_fire(weapon, target, offset) -> bool:
    """weapon.Fire(target, offset) as a one-weapon native session (M8.6):
    the decision and its effect. Returns Fire's bool: False for a weapon
    with no row, a target the mirror cannot name, or a decision or launch
    the mirror cannot make (each a counted no-fire, its writes rolled
    back): never Python's Fire, so a shot is never made twice."""
    h = _sdk_leaf(weapon, (5, 6, 7, 8))
    if h is None:
        return False
    th = REF_NONE if target is None else _handle_of(target, "Object")
    if th == REF_UNREPRESENTABLE:
        _k1_no_fire("unnamed_target", "a Fire whose target the mirror "
                    "cannot name")
        return False
    ships = _weapon_ship(weapon)
    if target is not None:
        ships.append(target)
    # The cannon decision's `ship.GetTarget()` fallback (target None, no
    # stamped _target): SDK state the mirror does not hold, read here.
    ship_target = None
    if (target is None and _h.combat_get_ref(h, _fid("_target")) == REF_NONE
            and ships and hasattr(ships[0], "GetTarget")):
        st = ships[0].GetTarget()
        ship_target = REF_NONE if st is None else _handle_of(st, "Object")
    t, use_memo, drift = _k1_entry(ships)
    _h.combat_k1_begin_fire(
        h, th, (offset.x, offset.y, offset.z)
        if isinstance(offset, TGPoint3) else None, ship_target,
        t, use_memo, drift)
    fired = bool(run_k1(0.0))
    if target is not None and th >= 0:
        # The kernel wrote `_target = target` in the row only: keep the
        # referent alive as a Python write would (OwnedRef's `_keep`; spec
        # §3.3, the Task 7 ruling). Liveness only, never read.
        try:
            if _h.combat_get_ref(h, _fid("_target")) == th:
                weapon.__dict__["_target_keep"] = target
        except ValueError:
            pass
    return fired


def k1_can_fire(weapon) -> int:
    """weapon.CanFire() from the mirror (M8.6): the native rule's answer as
    an int, its `_depleted = False` made through the field's own setter (so
    the mirror, already answering as if it were made, agrees). 0 for a
    weapon with no row or one the mirror cannot answer for (a counted
    no-fire)."""
    h = _sdk_leaf(weapon, (5, 6, 7, 8))
    if h is None:
        return 0
    from engine.appc import weapon_subsystems as ws
    now = ws._game_time() if _weapon_kind(weapon) == 8 else 0.0
    try:
        ok, clear = _h.combat_k1_can_fire(h, now)
    except ValueError:
        _k1_no_fire("sdk_can_fire", "a CanFire the mirror cannot answer")
        return 0
    if clear:
        # The latch clear, in the record (the weapon's C methods' member).
        _h.combat_set_i(h, _fid("_depleted"), 0)
    return 1 if ok else 0


def tractor_force_step(ships, dt) -> None:
    """engine.appc.tractor.advance_tractors(ships, dt): one native step of
    the tractor force (tractor_force.h; fire control native only, R7), in
    the motion stage (`motion.tractors`, ship_motion.tick_tractors). The
    kernel writes the transform store itself, the engage geometry it
    captured into the system's row, which owns `_engage_state` (Stage 3b),
    and the zero velocity of each target HOLD damps into the target's row,
    which owns `_velocity` (Stage 3c, Task 7). `ships` None (the stage): the
    native roster, every ship of every set, rocks included (iter_ships'
    order; native App layer Stage 3c, Task 7), read in C++; a list: those
    ships. A ship with no Object row does nothing (k1_no_fire tractor_row,
    logged once); a tractor the mirror cannot name moves nothing (logged
    once). Raises before configure() (_require_live)."""
    _require_live()
    handles = None
    row_less = 0
    if ships is not None:
        handles = []
        for ship in ships:
            h = _h.handle_of(ship) if hasattr(ship, "__dict__") \
                else None
            if h is None or (h >> _KIND_SHIFT) != _kind("Object"):
                if getattr(ship, "GetTractorBeamSystem", None) is not None:
                    row_less += 1
                continue
            handles.append(h)
    try:
        _zero, _captures, _applied, skipped, native_row_less = \
            _h.combat_tractor_force_step(handles, dt)
    finally:
        site_compute_taken(TIMER_TRACTORS)
    for _ in range(row_less + native_row_less):
        _k1_no_fire("tractor_row", "a ship with no mirror row: its "
                    "tractor moves nothing")
    if skipped:
        _log_once("tractor_force_skipped", "a tractor the mirror cannot "
                  "name moved nothing")


# ── K0: the native charging kernel's driver (native weapon state) ─────────
#
# native/src/combat/include/dauntless/combat/k0_charging.h is the contract;
# spec docs/superpowers/specs/2026-11-02-native-weapon-state-design.md §4.3.
# host_loop._advance_weapons(ships, dt) asks k0_weapons first: K0 steps
# every weapon of every ship from the mirror (the per-tick model: the awake
# list is never consulted or changed, and nothing is put to sleep) in ONE
# next() call, which returns DONE; its writes are made in the rows only
# (native App layer Stage 3b: the rows own every field K0 writes) and the
# binding appends its queue entries before returning it. A firing bank
# drained dry, a reload and a pulse cannon's watcher line are row writes
# plus LOOP_STOP / TORPEDO_RELOAD /
# WATCH entries in the combat effect queue, delivered at the tick boundary
# -- or, for a session begun while nothing defers, at its end (run_k0 opens
# effect_queue.session(), ruling F3).
#
# NO PYTHON MID-KERNEL (native App layer Stage 3b; spec
# docs/superpowers/specs/2026-11-13-native-app-stage3b-weapons-design.md
# §4.1, §4.4; our design, fire control's k1_no_fire precedent). What the
# mirror cannot represent -- k0_charging.h REFUSALS: no_row,
# not_weapon_system, stale_row, slot_heal, power_level, parent,
# unrepresentable, unknown_kind -- is a counted refusal
# (counts()["k0_refusals"]) with the do-nothing outcome: that weapon, or
# that whole ship, is not charged or reloaded this tick. Each reason is
# logged once (_log_once). It is never handed to Python.
#
# NO OVERRIDE GUARD (phase 6 A2; the Appc contract): a class or instance
# patch of a method the walk stands in for (UpdateCharge, ReloadTorpedo,
# StopFiring, _broadcast_reload, a system's IsOn, a ship's group getters,
# FloatRangeWatcher._update, ...) is not called while K0 runs. BC's
# per-tick update was internal C++ no script could override.

# k0_weapons has no stand-down (Stage 3b spec §4.5: no switch; an audit
# stands no kernel down).
_k0_done_id = None

#: What each K0 refusal means, for its one log line (k0_charging.h
#: REFUSALS).
_K0_REFUSAL_TEXT = {
    "no_row": "a ship with no mirror row",
    "not_weapon_system": "a ship whose weapon group the mirror cannot read",
    "stale_row": "a weapon whose row is gone",
    "slot_heal": "a torpedo tube whose slot lists disagree with its "
                 "capacity",
    "power_level": "a phaser bank whose power level names no discharge "
                   "entry",
    "parent": "a weapon whose parent system the mirror cannot read",
    "unrepresentable": "a weapon the mirror cannot name (an unnamed child, "
                       "property or ammo row)",
    "unknown_kind": "a weapon of no kind the kernel steps",
    "watcher": "a pulse cannon whose charge watcher it does not own",
}


def _k0_done() -> int:
    global _k0_done_id
    if _k0_done_id is None:
        _k0_done_id = _h.combat_k0_kinds()["DONE"]
    return _k0_done_id


def _k0_log_refusals(names) -> None:
    """The K0 refusals counted for the first time (a DONE record's
    refused_new): one line each (spec 2026-11-13 §4.1)."""
    for name in names:
        _log_once(("k0_refusal", name), "charging: %s -- not charged or "
                  "reloaded this tick (k0_refusal %s)"
                  % (_K0_REFUSAL_TEXT.get(name, name), name))


def k0_weapons(ships, dt) -> None:
    """host_loop._advance_weapons(ships, dt) through K0: every weapon of
    every ship is stepped or refused (counts()["k0_refusals"])."""
    _require_live()
    drain()                     # a session start (ruling R2)
    global _ws, _step_memo
    if _ws is None:
        from engine.appc import weapon_subsystems
        from engine.core import step_memo
        _ws, _step_memo = weapon_subsystems, step_memo
    if type(ships) is not list:
        ships = list(ships)
    # The clock every tube of this step reads (WSM D5): one read, Python's
    # own _game_time (its failure is its 0.0 and its log, WSM A10).
    _h.combat_k0_begin(ships, dt, _ws._game_time())
    run_k0()


def run_k0() -> None:
    """Drive the open K0 session to DONE (see the section comment). On any
    exception the session is abandoned (the kernel undoes what it had not
    returned) and re-raised -- the setup before the record included, or the
    open session would make every later begin raise.

    THE EFFECT QUEUE (ruling F3): begun while nothing defers (a caller
    stepping weapons outside the tick's scope), the session opens its own
    deferral and delivers its kernel's entries at its end, in emission
    order; inside the tick's scope that one delivers. An abandoned session
    keeps the entries already queued (ruling F5)."""
    try:
        with _effect_queue.session():
            _run_k0()
    finally:
        _compute_taken(0)


def _run_k0() -> None:
    """run_k0's one call, inside the session's deferral. K0 writes the rows
    only (they own every field it writes, Stage 3b) and its queue entries
    name rows by handle: no applier context."""
    try:
        done = _k0_done()
        rec = _h.combat_k0_next()
        if rec[0] != done:
            raise RuntimeError("combat K0: unknown record %r" % (rec,))
        _h.combat_k0_end()
        if rec[1]:
            _k0_log_refusals(rec[1])
    except BaseException:
        if _h.combat_k0_open():
            _h.combat_k0_abandon()
        # A raise after the walk (its write delivery) lost the record, whose
        # refused_new bits the kernel has already marked reported: log
        # every reason counted so far instead (_log_once keeps it to one
        # line each). Never masks the exception being raised.
        try:
            _k0_log_refusals([k for k, n in
                              _h.combat_k0_counts()["k0_refusals"].items()
                              if n])
        except Exception:
            pass
        raise


# ── K2: the native beam kernel's driver (phase 2) ───────────────────────────
#
# native/src/combat/include/dauntless/combat/k2_beams.h is the contract. The
# kernel walks the `cb.phasers` loop (its frozen Python oracle:
# tests/helpers/oracle_k2.py, _phaser_step_ship) over the mirror in ONE
# combat_k2_next() call, which returns DONE (native App layer Stage 3b: no
# Python mid-kernel). Its writes (`_dwell`, the stops) are made in the rows
# only, which own them; the binding applies every damage pulse's writes in one
# batch after the walk (spec 2026-11-13 §3.2, until Stage 3d) and appends the
# queue entries (a firing bank's LOOP_STOP, each pulse's HIT_PRESENT /
# WEAPON_HIT ...). After DONE run_k2 drains the resting contacts the kernel
# queued: the drain presents every one natively (native/src/host/
# k2_present.h, with the constants _k2_send_present_constants sent; Stage
# 9+10 Task E1): presentation, after the kernel.
#
# NO PYTHON MID-KERNEL (spec 2026-11-13 §4.1-§4.4; our design, fire
# control's k1_no_fire precedent). What the mirror answers is answered
# natively (a target with no real IsDead is dead; a non-ship target's
# shields never block). What it cannot represent -- k2_beams.h REFUSALS --
# is a counted refusal (counts()["k2_refusals"]) with the do-nothing
# outcome stated there (a bank or ship skipped this tick, a pulse missed or
# not applied, a beam unblocked, a target not detected). Each reason is
# logged once (_log_once). Nothing is handed to Python.
#
# THE APPC CONTRACT (Mark, 2026-11-13; spec §4.2). The kernel computes, from
# the mirror, what host_loop's loop body and the functions and methods it
# calls would answer (k2_beams.h, THE STOOD-IN NAMES). A Python override or
# patch of one -- a mod's subclass, a test's spy (combat.apply_hit
# included), an instance attribute -- is NOT obeyed: BC's engine never saw
# one. The engine's own classes override one another freely
# (DamageableObject adds IsDead): the kernel ports those
# (tests/unit/test_native_k2_override_guard.py, statically, reads
# _K2_ROLES). Presentation internals are not a mod surface either (ruling
# Q5, spec 2026-11-02-combat-effect-queue; roadmap decision 2): the drain
# presents every rest natively (Stage 9+10 Task E1; the deleted
# hit_feedback.beam_contact / host_loop._phaser_contact), reading the bank's
# values from its row, so a patch of (the since-deleted) hit_feedback._mesh_xyz,
# host_io.shield_hit / world_to_body, hit_vfx.spawn, combat.
# weapon_splash_radius or a bank getter is not obeyed for a rest. The
# differentials and the golden spies see the drain's presentation through
# the TEST-ONLY presentation observer (presentation_observer.h).

_k2_done_id = None
_k2_hl = None
_k2_cheats = None

_K2_SUBSYSTEM_NAMES = ("GetWorldLocation", "GetPosition", "_climb_to_ship")
_K2_OBJECT_NAMES = ("IsDead", "IsHidden", "GetWorldLocation",
                    "GetWorldRotation", "GetContainingSet", "GetScale",
                    "GetRadius", "GetBaseRadius", "GetShields")
#: role -> (module, stock class name, the names it stands in for), in
#: isinstance order (a bank is a WeaponSystem, not a PhaserSystem): THE
#: STOOD-IN NAMES of k2_beams.h, which the static override guard
#: (tests/unit/test_native_k2_override_guard.py) checks the engine's own
#: classes against.
_K2_ROLES = (
    ("bank", "engine.appc.weapon_subsystems", "PhaserBank",
     _K2_SUBSYSTEM_NAMES + (
         "IsFiring", "IsBeamOn", "take_dwell", "accumulate_dwell",
         "_strip_emit_position", "_emitter_world_position", "GetLength",
         "GetDirection", "GetUp", "GetArcWidthAngles", "GetArcHeightAngles",
         "IsDisabled", "IsDestroyed",
         # THE DAMAGE PULSE (native damage Task 4) reads their values.
         "GetMaxDamage", "GetMaxDamageDistance", "GetDamageRadiusFactor")),
    ("system", "engine.appc.weapon_subsystems", "PhaserSystem",
     _K2_SUBSYSTEM_NAMES + (
         "GetNumWeapons", "GetWeapon", "GetNumChildSubsystems",
         "GetChildSubsystem", "IsOn", "IsDisabled", "IsDestroyed",
         "GetPowerLevel", "PP_LOW")),
    ("shield", "engine.appc.subsystems", "ShieldSubsystem",
     _K2_SUBSYSTEM_NAMES + ("HasShields", "IsOn", "IsDisabled",
                            "IsDestroyed")),
    ("cloak", "engine.appc.subsystems", "CloakingSubsystem",
     _K2_SUBSYSTEM_NAMES + ("IsCloaking", "IsDecloaking")),
    ("subsystem", "engine.appc.subsystems", "ShipSubsystem",
     _K2_SUBSYSTEM_NAMES),
    ("ship", "engine.appc.ships", "ShipClass",
     _K2_OBJECT_NAMES + ("GetPhaserSystem", "GetTargetSubsystem",
                         "is_using_target_offset", "GetTargetOffsetTG",
                         "GetCloakingSubsystem")),
    ("object", "engine.appc.objects", "ObjectClass", _K2_OBJECT_NAMES),
)

# The host_io module the K2 driver reads (k2_snapshot_stock).
_k2_host_io = None
# Classes with a row, in first-registration order (register, reclassify):
# the classes whose flags the mirror holds (representability: a row of a
# class not in _k2_seen_set has stale class flags).
_k2_seen: list = []
_k2_seen_set: set = set()
# [weakref.ref(ship_instances), its version, the iids table built on them].
# WEAK (our design, Stage 4c fixes §2): the map is keyed by ships, and held
# here it kept a dropped scene's ships alive until reset() or forget_rows.
# Nothing needs the map itself: the table holds handles, and the kernels
# keep their own copies. A dead ref is never `is` a live map's ref, so a
# new map at a dead one's address is still a different key.
_k2_iids_cache = [None, -1, None]
# The key of the iids table the kernel holds (it keeps it across sessions):
# [the cache's weakref.ref to ship_instances, or None, version]; _K2_UNSENT
# before any, and again after forget_rows (every handle changes, and
# combat_clear empties the table). Weak through the cache's ref, as it.
_K2_UNSENT = object()
_k2_iids_sent = [_K2_UNSENT, -1]


def k2_snapshot_stock(host_loop_module) -> None:
    """Called by host_loop once it has defined the `cb.phasers` loop body:
    the modules the K2 driver reads."""
    global _k2_host_io, _k2_hl, _k2_cheats
    from engine import host_io
    import engine.dev_combat_cheats as cheats
    _k2_host_io = host_io
    _k2_hl, _k2_cheats = host_loop_module, cheats


def _k2_done() -> int:
    global _k2_done_id
    if _k2_done_id is None:
        _k2_done_id = _h.combat_k2_kinds()["DONE"]
    return _k2_done_id


#: What each K2 refusal means, and its outcome, for its one log line
#: (k2_beams.h REFUSALS).
_K2_REFUSAL_TEXT = {
    "unslotted_ship": "a ship with no mirror row -- its beam step skipped",
    "not_ship_class": "a ship that is not a ShipClass -- its beam step "
                      "skipped",
    "part_stale": "a posed part slot the walk reads is stale -- that ship's "
                  "or bank's beam step skipped",
    "stale_row": "a row the walk reads is gone or unnamed -- that ship's or "
                 "bank's beam step skipped",
    "stub_or_unplaced": "a ship or target with no placed transform -- that "
                        "ship's or bank's beam step skipped",
    "gate": "a phaser system whose offline gate the mirror cannot read -- "
            "its ship's beam step skipped",
    "other": "a phaser system or bank the walk cannot read -- that ship's "
             "or bank's beam step skipped",
    "system_stop": "an offline phaser system with a child the walk cannot "
                   "stop -- its ship's beam step skipped",
    "bank_stop": "a firing bank whose stop the walk cannot log -- the bank "
                 "skipped",
    "can_detect": "a sensor question the mirror cannot answer -- not "
                  "detected, the bank stops",
    "aim_point": "an aim point the mirror cannot read -- the bank does not "
                 "fire",
    "shields_block": "a target's shields the mirror cannot read -- the bank "
                     "does not fire",
    "bubble": "a shield bubble the mirror cannot compute -- the pulse "
              "misses",
    "resolve_hit": "a hit point the mirror cannot trace -- the pulse misses",
    "blocker": "a beam blocker the mirror cannot decide -- the beam is "
               "unblocked",
    "pulse_context": "a damage context the mirror cannot hold -- the pulse "
                     "is not applied",
    "pulse_unrepresentable": "a target the mirror cannot name whole -- the "
                             "pulse is not applied",
    "pulse_level": "a phaser power level with no intensity -- the pulse is "
                   "not applied",
    "pulse_fallback": "a hit the native damage chain cannot apply -- the "
                      "pulse is not applied",
    # The drain's (k2_present.h; E1 review M2), named by combat_k2_drain.
    "k2_present_unpresentable": "a resting contact the drain cannot present "
                                "(its shields unknown, a power level with "
                                "no intensity, an instance with no view "
                                "offset) -- nothing is drawn for it",
}


def _k2_log_refusals(names) -> None:
    """The K2 refusals counted for the first time (DONE's refused_new): one
    line each (spec 2026-11-13 §4.1)."""
    for name in names:
        _log_once(("k2_refusal", name), "phasers: %s this tick "
                  "(k2_refusal %s)" % (_K2_REFUSAL_TEXT.get(name, name),
                                        name))


def _k2_ship_handles(ships) -> list:
    """Each ship's Object handle for begin (-1: no row; the kernel refuses
    it, `unslotted_ship`), read through combat_k2_scan_rows. What the mirror
    cannot represent is the kernel's refusal (k2_beams.h REFUSALS), and a
    class override is not honoured (the Appc contract)."""
    return _h.combat_k2_scan_rows(ships, _kind("Object"), _KIND_SHIFT)


class _K2Walk(_K1Walk):
    """run_k2's pin set (k2_beams.h, PINNING): what a damage pulse's
    entries name (the binding's resolver pins them) and what a drained rest
    names."""

    __slots__ = ()


def _k2_player_handle() -> int:
    """combat.shields_block's player, as a handle (-1: None, or an object
    with no Object row, which never equals a walked target's)."""
    import App
    try:
        game = (App.Game_GetCurrentGame()
                if hasattr(App, "Game_GetCurrentGame") else None)
        player = (game.GetPlayer()
                  if game is not None and hasattr(game, "GetPlayer")
                  else None)
    except Exception:
        player = None
    h = slot(player) if player is not None else None
    return REF_NONE if h is None else h


def _k2_iids(ship_instances) -> dict:
    """{Object handle: iid} for a TrackedInstances, cached on (the map, its
    version): a live object's handle never changes (Stage 3e deleted _drop;
    only a test's forget_rows changes every handle, and it empties this
    cache)."""
    c = _k2_iids_cache
    if c[0] is not None and c[0]() is ship_instances \
            and c[1] == ship_instances.version:
        return c[2]
    table = _iids_table(ship_instances)
    c[:] = [weakref.ref(ship_instances), ship_instances.version, table]
    return table


def _iids_table(ship_instances) -> dict:
    """{Object handle: iid} for any mapping of ship -> iid, built now (a
    ship with no row is left out). _k2_iids caches it per TrackedInstances
    version; the beam feed builds it every call for a plain mapping."""
    table = {}
    for ship, iid in ship_instances.items():
        h = slot(ship)
        if h is not None:
            table[h] = iid
    return table


_UNSET = object()


class _K2Context:
    """The per-step context the kernel cannot read from the mirror
    (k2_beams.h, K2Context), sent once at begin (no Python runs mid-walk):
    the iids table only when its key differs from the one the kernel holds,
    the cheat flag (and the player only while it is on), and the viewing
    set's view offset only while some ship has an instance."""

    __slots__ = ("instances", "version", "iids", "cheat", "player", "view",
                 "staged", "sent")

    def __init__(self, ship_instances, sent=None) -> None:
        # The key of the iids table the kernel holds: K2's (_k2_iids_sent),
        # or K3's own (_k3_iids_sent): each kernel keeps its own table.
        self.sent = _k2_iids_sent if sent is None else sent
        self.instances = ship_instances
        self.version = -1
        self.iids = None
        self.cheat = None
        self.player = None
        self.view = _UNSET
        self.staged = None

    def delta(self) -> dict:
        """The context keys to send. "iids" only when the table's key
        differs from the one the kernel holds (`sent`): the caller commits
        the staged key once the kernel took it (commit)."""
        d = {}
        si = self.instances
        if si is not None:
            if si.version != self.version:
                self.version = si.version
                self.iids = _k2_iids(si)
                c, sent = _k2_iids_cache, self.sent
                if sent[0] is not c[0] or sent[1] != c[1]:
                    d["iids"] = self.iids
                    self.staged = c[:2]
        elif self.sent[0] is not None:
            d["iids"] = {}
            self.staged = [None, -1]
        cheat = bool(_k2_cheats.disable_npc_shields_active())
        player = _k2_player_handle() if cheat else REF_NONE
        if cheat != self.cheat or player != self.player:
            self.cheat, self.player = cheat, player
            d["npc_shields_off"] = cheat
            d["player"] = player
        self._view_delta(d)
        return d

    def _view_delta(self, d) -> None:
        """The viewing set's view offset, when it changed (only while some
        ship has an instance: no instance, no view offset is read)."""
        if self.iids:
            from engine.systems import frames
            view = frames.viewing_set()
            if view is not self.view:
                self.view = view
                h = _slot_of(view) if view is not None else None
                d["view_offsets"] = (
                    {} if h is None or (h >> _KIND_SHIFT) != _kind("Set")
                    else {h: frames.view_offset(view)})

    def commit(self) -> None:
        """The kernel took the last delta: its table's key is the staged one."""
        if self.staged is not None:
            self.sent[:] = self.staged
            self.staged = None


class _K2PhaserContext(_K2Context):
    """K2's per-step context with THE BLOCKER's (k2_beams.h): the planets of
    the sets the step's ships are in (combat_k2_planets) and a view offset
    for every one of those sets and for -1 (no set) -- not only the viewing
    set's, so a blocker candidate with an instance in any of them is traced
    natively. Read once, at begin: no Python runs mid-walk."""

    __slots__ = ("ships", "planet_instances", "sets", "stale")

    def __init__(self, ship_instances, ships, planet_instances) -> None:
        super().__init__(ship_instances)
        self.ships = ships
        self.planet_instances = planet_instances
        self.sets = ()
        self.stale = True

    def _view_delta(self, d) -> None:
        frames = _frames()
        view = frames.viewing_set()
        if not self.stale and view is self.view:
            return
        self.view = view
        if self.stale:
            self.stale = False
            # The step's sets and their planet rows, read natively (Stage 4c
            # Task 4; the walk's recorded vectors are tests/fixtures/
            # k2_planets_vectors.json).
            self.sets, d["planets"] = _h.combat_k2_planets(
                self.ships, self.planet_instances)
        offsets = {REF_NONE: None}
        for h, pSet in self.sets:
            offsets[h] = frames.view_offset(pSet)
        d["view_offsets"] = offsets


# THE BLOCKER's planets (k2_beams.h; beam_block.h BeamPlanet) are read by
# _dauntless_host.combat_k2_planets(ships, planet_instances) -> (sets, rows)
# (native App layer Stage 4c Task 4, spec 2026-11-15-native-app-stage4c-
# rosters-design.md section 2.4): the step's sets -- every set a ship of the
# step is in (`_containing_set`, from its Object row), once, in first-seen
# order, Set-rowed only
# -- and, for each, its Planets (a Sun included) in the set's object order,
# each only when its containing set IS that set, as (set handle, Object
# handle or -1, cx, cy, cz, collisions.world_radius(planet),
# planet_instances.get(planet), bool(planet.IsHidden())). The Python walk it
# replaced was frozen as an oracle, then recorded as vectors and retired
# (Stage 7d Task 5): tests/fixtures/k2_planets_vectors.json.


def run_k2(ships, dt, ship_instances) -> None:
    """Drive the open K2 session: ONE combat_k2_next() call, which returns
    DONE (the walk writes the rows only -- they own every weapon field it
    writes, Stage 3b -- and the binding applies the damage pulses' writes
    in one batch and appends the queue entries before it returns);
    then the resting contacts the kernel queued are drained: the drain
    presents every one natively (native/src/host/k2_present.h: the shield
    splash, or the hull flash and sparks; Stage 9+10 Task E1). The refusals
    counted for the first time are logged (_k2_log_refusals). On any
    exception the session is abandoned (the kernel undoes what it wrote; an
    abandoned walk's queue of resting contacts is dropped unpresented, its
    effect-queue entries kept: ruling F5) and the exception re-raised.

    THE EFFECT QUEUE (ruling F3): begun while nothing defers (a caller
    stepping `cb.phasers` outside the tick's scope), the session opens its
    own deferral and delivers what it produced at its end, in emission
    order."""
    try:
        with _effect_queue.session():
            _run_k2(ships, dt, ship_instances)
    finally:
        _compute_taken(2)


def _run_k2(ships, dt, ship_instances) -> None:
    """run_k2's one call and its drain, inside the session's deferral."""
    walk = _K2Walk()
    prev = _UNSET
    try:
        prev = _h.combat_set_applier(_applier_context(walk))
        rec = _h.combat_k2_next()
        if _h.combat_k2_take_hits():
            _kernel_hits_landed(ship_instances)
        if rec[0] != _k2_done():
            raise RuntimeError("combat K2: unknown record %r" % (rec,))
        if rec[1]:
            _k2_log_refusals(rec[1])
        fresh = _h.combat_k2_drain()
        if fresh:
            _k2_log_refusals(fresh)
        _h.combat_k2_end()
    except BaseException:
        if _h.combat_k2_open():
            _h.combat_k2_abandon()
        # A raise in the walk's delivery lost the record, whose refused_new
        # bits the kernel has already marked reported: log every reason
        # counted so far instead (_log_once keeps it to one line each).
        # Never masks the exception being raised.
        try:
            counts = _h.combat_k2_counts()
            _k2_log_refusals([k for k, n in counts["k2_refusals"].items()
                              if n] + (["k2_present_unpresentable"]
                                       if counts["k2_present_unpresentable"]
                                       else []))
        except Exception:
            pass
        raise
    finally:
        if prev is not _UNSET:
            _h.combat_set_applier(prev)


_tracked_cls = None


def _tracked_instances():
    global _tracked_cls
    if _tracked_cls is None:
        from engine.core.tracked_instances import TrackedInstances
        _tracked_cls = TrackedInstances
    return _tracked_cls


def _k2_present_constants() -> tuple:
    """What the drain's native presentation reads from Python (k2_present.h),
    each from its one home: the shield splash's intensity and default
    radius, host_loop.PHASER_INTENSITY_SCALE and Severity.HULL. The hull
    visual's spark policy is the body it shares with HIT_PRESENT
    (hit_present.h), pushed at hit_feedback's import."""
    from engine.appc import combat, hit_feedback as hf
    return (float(hf.shield_impact_intensity("phaser")),
            float(combat.PHASER_DEFAULT_DAMAGE_RADIUS),
            tuple(float(x) for x in _k2_hl.PHASER_INTENSITY_SCALE),
            int(hf.Severity.HULL))


def _k2_send_present_constants() -> None:
    """The drain's presentation constants (_k2_present_constants), never
    C++ literals: sent when they differ from what was last sent (spec
    2026-11-02 §4.4; Stage 9+10 Task E1)."""
    if _k2_hl is None:          # host_loop's import takes the snapshot
        import engine.host_loop  # noqa: F401
    consts = _k2_present_constants()
    if consts != _k2_present_sent[0]:
        _h.combat_k2_present_constants(*consts)
        _k2_present_sent[0] = consts


def k2_phasers(ships, dt, ship_instances, planet_instances=None) -> bool:
    """host_loop's `cb.phasers` step through K2: always True (every ship
    stepped, or refused: counts()["k2_refusals"]); host_loop ignores the
    value. There is no switch to check and no whole-step stand-down
    (spec 2026-11-13 §4.6, our design): a
    `ship_instances` that is a plain mapping has its table sent every
    step, and the audit runs the kernel. `planet_instances` is host_loop's
    (Planet -> InstanceId): THE BLOCKER's planets read their instance from
    it (k2_beams.h)."""
    _require_live()
    drain()                     # a session start (ruling R2)
    if _k2_hl is None:          # host_loop's import takes the snapshot
        import engine.host_loop  # noqa: F401
    handles = _k2_ship_handles(ships)
    if _pulse_stale:            # a mission swap's reset, before GameLoop.tick
        refresh_stale_pulse_params()
    # A step boundary: the K1 pump's effects may have bumped the generation.
    resolve_stale_part_slots(ships)
    _k2_send_present_constants()
    plain = (ship_instances is not None
             and type(ship_instances) is not _tracked_instances())
    cx = _K2PhaserContext(None if plain else ship_instances, ships,
                          planet_instances)
    ctx = cx.delta()
    if plain:
        # A plain mapping: its table is built and sent every step, and the
        # key reads unsent, so a TrackedInstances after it is sent again.
        ctx["iids"] = _iids_table(ship_instances)
    ctx["trace"] = _k2_host_io._h is not None
    ctx["pulse"] = _k2_pulse_ctx(ship_instances)
    t, use_memo, drift = _k1_clocks()
    _h.combat_k2_begin(handles, dt, t, use_memo, drift, ctx)
    if plain:
        _k2_iids_sent[:] = [_K2_UNSENT, -1]
    else:
        cx.commit()
    run_k2(ships, dt, ship_instances)
    return True


# ── The beam render feed (phase 6 follow-up 1) ──────────────────────────────
#
# native/src/combat/include/dauntless/combat/beam_feed.h is the contract.
# host_loop._push_combat_render_data calls beam_feed once a frame: both beam
# render feeds built from the mirror, with no Python fallback and no
# stand-down (phase 6 follow-up 4) -- the audit and a ship_instances that
# is a plain dict draw natively; the only early
# return is host_io with no native module (nothing to draw into). A patched
# getter or helper is NOT obeyed (spec Part A). An item the mirror cannot
# answer (a ship with no row, a set whose row frame is unresolved, an unset
# colour, ...) is skipped, counted by reason (beam_feed_counts, on the frame
# profiler's report line) and its reason logged once; every other item is
# drawn.

# Frames the native feed built, and the items it skipped since the last
# reset, by reason: the binding's (beam_feed.h, BeamSkip, in its order) and
# "view_row" (the viewed set has no Set row: nothing is drawn that frame).
# "blocker" drops nothing: the beam was drawn to its target's endpoint
# because the mirror could not answer its blocker check (K2's refusal
# `blocker` lands the damage there too).
beam_feed_native = 0
_BEAM_SKIPS = ("ship_row", "not_ship_class", "target_row", "containing_set",
               "frames", "part_stale", "mount_unknown", "colour_unset",
               "shields", "geometry", "error", "blocker", "view_row")
_beam_skips = dict.fromkeys(_BEAM_SKIPS, 0)
# The key of the iids table combat_beam_feed holds (it keeps its own, apart
# from K2's and K3's): as _k2_iids_sent.
_beam_iids_sent = [_K2_UNSENT, -1]
_beam_step_memo = None


def reset_beam_feed_counts() -> None:
    global beam_feed_native
    beam_feed_native = 0
    for k in _BEAM_SKIPS:
        _beam_skips[k] = 0


def _feed_ready():
    """The host_loop module the feeds read their knobs from, or None when
    host_io has no native module (nothing to draw into). Imports host_loop
    if it is not yet (its import takes the K2 snapshot, which _K2Context's
    cheat read needs). Raises before configure() (_require_live)."""
    _require_live()
    hl = _k2_hl
    if hl is None:
        from engine import host_loop as hl
    hio = _k2_host_io
    if hio is None:
        from engine import host_io as hio
    if hio._h is None:
        return None
    return hl


def _view_handle(fr, skips, feed):
    """(the viewed set, its Set handle), -1 for none; a viewed set with no
    Set row is -1 too (nothing drawn), counted once as "view_row"."""
    view = fr.viewing_set()
    if view is None:
        return view, -1
    vh = _slot_of(view)
    if type(vh) is not int or (vh >> _KIND_SHIFT) != _kind("Set"):
        _count_skips(skips, {"view_row": 1}, feed)
        return view, -1
    return view, vh


def _count_skips(table, got, feed) -> None:
    """Add one frame's {reason: n} into `table`, each reason's first
    occurrence logged once. A VFX entry's "frames" skip is worded as what it
    is since the frames moved onto the Set rows (Stage 11+12 Task A3): an
    entry in a set outside the set manager (which the deleted table, built
    from the manager's sets, never held) or whose frame is unresolved
    (frames.frame_of raised at the set's door)."""
    for why, n in got.items():
        table[why] = table.get(why, 0) + n
        if feed == "vfx feed" and why.endswith("_frames"):
            _log_once((feed, why),
                      "%s: an entry in a set outside the set manager, or "
                      "whose frame is unresolved (frames.frame_of raised at "
                      "its door), was skipped (%s); the rest of the frame "
                      "is drawn" % (feed, why))
            continue
        _log_once((feed, why),
                  "%s: an item the mirror cannot answer was skipped (%s); "
                  "the rest of the frame is drawn" % (feed, why))


def beam_feed(ships, ship_instances, planet_instances=None) -> bool:
    """This frame's phaser and tractor beam feeds, built natively from the
    mirror and pushed: True. False only when host_io has no native module
    (nothing is pushed). Part slots made stale since the last step boundary
    are resolved first (O(1) when none is), so a late bump cannot reach the
    aim points.

    A phaser beam ends on the first object in its path, as the damage step
    lands it (beam_feed.h, THE BLOCKER; beam_block.h first_blocker): the
    candidates are `ships` in order, and the planets of their sets as K2
    sends them (combat_k2_planets, each with its `planet_instances` entry:
    host_loop's Planet -> InstanceId). A blocker question the mirror cannot
    answer (beam_block.h NeedPython) keeps that beam's target endpoint,
    counted "blocker" -- as K2 counts its refusal `blocker` (unblocked), so
    the drawn beam and the damage agree. A class override is not obeyed
    (the Appc contract)."""
    global beam_feed_native, _beam_step_memo
    hl = _feed_ready()
    if hl is None:
        return False
    if type(ships) is not list:
        ships = list(ships)
    resolve_stale_part_slots(ships)
    if _beam_step_memo is None:
        from engine.core import step_memo
        _beam_step_memo = step_memo
    fr = _frames()
    view, vh = _view_handle(fr, _beam_skips, "beam feed")
    if ship_instances is None or \
            type(ship_instances) is _tracked_instances():
        cx = _K2Context(ship_instances, sent=_beam_iids_sent)
        plain = False
    else:
        # A plain mapping: its table is built and sent every call, and the
        # key reads unsent, so a TrackedInstances after it is sent again.
        cx = _K2Context(None, sent=_beam_iids_sent)
        plain = True
    # The view as already sent: delta() then skips K2's view_offsets,
    # which the feed does not read (it reads the Set rows' frames).
    cx.view = view
    ctx = cx.delta()
    if plain:
        ctx["iids"] = _iids_table(ship_instances)
    ctx["view"] = vh
    ctx["origin"] = fr.render_origin()
    ctx["use_memo"] = _beam_step_memo.active()
    ctx["width_mutator"] = hl.PHASER_BEAM_WIDTH_MUTATOR
    ctx["phaser_brightness"] = hl.PHASER_BEAM_BRIGHTNESS
    ctx["tractor_brightness"] = hl.TRACTOR_BEAM_BRIGHTNESS
    ctx["tractor_end_width_scale"] = hl.TRACTOR_BEAM_END_WIDTH_SCALE
    # THE BLOCKER: the K2 rows, so the drawn end and the damage agree.
    ctx["planets"] = _h.combat_k2_planets(ships, planet_instances)[1]
    try:
        _n_p, _n_t, skipped = _h.combat_beam_feed(ships, ctx)
    except BaseException:
        _beam_iids_sent[:] = [_K2_UNSENT, -1]   # resend next frame
        raise
    if plain:
        _beam_iids_sent[:] = [_K2_UNSENT, -1]
    else:
        cx.commit()
    if skipped:
        _count_skips(_beam_skips, skipped, "beam feed")
    beam_feed_native += 1
    return True


def beam_feed_counts() -> dict:
    """Since the last reset(): {"native": frames built natively,
    "skips": {reason: items skipped}} (every reason, zeros included)."""
    return {"native": beam_feed_native, "skips": dict(_beam_skips)}


# ── The torpedo render feed (phase 6 follow-up 1b) ──────────────────────────
#
# native/src/combat/include/dauntless/combat/torpedo_feed.h is the contract.
# host_loop._push_combat_render_data calls torpedo_feed once a frame: the
# torpedo descriptors and the torpedo lights built from the K3 torpedo table
# and each row's visual record (Torpedo.__init__'s default, replaced at
# Create*Model), the lights blended with the Python explosion and emitter
# lights under the per-category budget (set_dynamic_lights_budgeted;
# torpedo_feed.h budget_lights). There is no Python copy of either feed and
# no stand-down (phase 6 follow-up 4): the table follows the mirror, so the
# audit draws natively; the only early
# return is host_io with no native module. A dirty table is rebuilt first,
# as K3 rebuilds it; a `projectiles._active` replaced by a plain list (no
# hooks keep the table in step) is rebuilt every frame and left dirty for
# K3; a torpedo listed twice gets one row for
# the frame (its repeats skipped, "duplicate") and the table is left dirty
# for K3. A torpedo the table cannot answer is skipped, counted by reason
# (torpedo_feed_counts, on the frame profiler's report line) and its reason
# logged once; every other torpedo is drawn.

torpedo_feed_native = 0
# The binding's reasons (torpedo_feed.h, TorpedoSkip, in its order), then
# "duplicate" (a repeat of a torpedo listed twice) and "view_row" (the viewed
# set has no Set row: nothing is drawn that frame).
_TORP_SKIPS = ("rows", "unrepresentable", "no_visual", "transform",
               "containing_set", "frames", "c_int", "error", "duplicate",
               "view_row")
_torp_skips = dict.fromkeys(_TORP_SKIPS, 0)


def reset_torpedo_feed_counts() -> None:
    global torpedo_feed_native
    torpedo_feed_native = 0
    for k in _TORP_SKIPS:
        _torp_skips[k] = 0


def torpedo_feed(ship_instances, ship_emitters, player) -> bool:
    """This frame's torpedo descriptors and dynamic lights, built natively
    and pushed: True. False only when host_io has no native module (nothing
    is pushed). The explosion lights are the native explosion-light
    table's, built in the same call (vfx_bindings.h; an explosion the Set
    rows' frames cannot answer is skipped, counted in vfx_feed_counts as
    "explosion_set_row" / "explosion_frames"); the emitter lights the
    native render feed's
    (`ship_instances`, `ship_emitters`, `player` are theirs)."""
    global torpedo_feed_native
    hl = _feed_ready()
    if hl is None:
        return False
    if _k3_proj is None and "engine.appc.projectiles" not in sys.modules:
        from engine.appc import projectiles  # noqa: F401  (the registry's list)
    # The table made current for the frame (C): a plain `_active` list (no
    # hooks keep the rows in step) is rebuilt and left dirty for K3; a
    # repeat gets one row (its repeats skipped) and the table is left dirty.
    expected, repeats, redirty = _h.torpedo_table_feed_prepare()
    fr = _frames()
    view, vh = _view_handle(fr, _torp_skips, "torpedo feed")
    eye = hl._last_camera_eye
    try:
        _n_t, _n_l, skipped = _h.combat_torpedo_feed({
            "view": vh,
            "origin": fr.render_origin(),
            "brightness": hl.TORPEDO_BRIGHTNESS,
            "light_radius_scale": hl._TORPEDO_LIGHT_RADIUS_SCALE,
            "light_intensity": hl._TORPEDO_LIGHT_INTENSITY,
            "fade_start": hl.DYN_LIGHT_FADE_START_GU,
            "cull": hl.DYN_LIGHT_CULL_GU,
            "eye": None if eye is None else tuple(eye),
            "expected_rows": expected,
        })
    finally:
        if redirty:
            torpedo_table_mark_dirty()  # K3 still sees the repeat
    if repeats and vh != -1:
        skipped = dict(skipped, duplicate=repeats)
    if skipped:
        _count_skips(_torp_skips, skipped, "torpedo feed")
    lights_skipped = _h.vfx_take_explosion_skips()
    if lights_skipped:
        _count_skips(_vfx_skips, lights_skipped, "vfx feed")
    # The torpedo descriptors are pushed; the lights blend with the
    # explosion lights (native, built above) and the emitter lights (the
    # native render feed's item E, native_render_feed.emitter_lights: per
    # ship, its Python body the fallback). An error in those is today's,
    # raised as set_dynamic_lights raises it.
    from engine.appc import native_render_feed
    # Item E iterates the render roster (Stage 11+12 Task D1): the session
    # map, whatever `ship_instances` was handed here.
    emitters = native_render_feed.emitter_lights(ship_emitters, player)
    _h.set_dynamic_lights_budgeted(
        emitters,
        (hl._LIGHT_CAP, hl._LIGHT_BUDGET_EXPLOSIONS,
         hl._LIGHT_BUDGET_TORPEDOES, hl._LIGHT_BUDGET_EMITTERS))
    torpedo_feed_native += 1
    return True


def torpedo_feed_counts() -> dict:
    """Since the last reset(): {"native": frames built natively,
    "skips": {reason: torpedoes skipped}} (every reason, zeros included)."""
    return {"native": torpedo_feed_native, "skips": dict(_torp_skips)}


# ── The VFX feeds (native App layer Stage 9+10 Task D2) ─────────────────────
#
# native/src/host/vfx_bindings.h is the contract. The hit VFX, the
# shockwaves and the warp-in flashes (and the "warp in" dial look) are built
# natively from the native VFX tables and pushed into the renderer's lists:
# host_loop's _build_shockwave / _warp_in_flash / _hit_vfx render-data
# builders and _warp_in_flash_params are deleted, with no Python copy. An
# entry the Set rows' frames cannot answer (a set with no Set row; a set
# outside the set manager, which the deleted table never held; a set whose
# frame is unresolved: Stage 11+12 Task A3) is skipped and counted
# (vfx_feed_counts), its reason logged once; every other entry is drawn. A
# "frames" skip is not always a difference from Python: frames.py dropped
# an entry in a set outside the view's frame too, and placed one only when
# both sets were mapped regions of one system (D2 review Low-1). The
# explosion lights are
# built by torpedo_feed's binding (they blend with its lights) and their
# skips counted here too. The particle emitters (Task D3,
# native/src/host/particle_records.h) are pushed by the same call, from the
# native particle registry, with the same frame context: host_loop's
# _build_particle_render_data is deleted. An emitter attaches through its
# row's render instance; an emitter the Set rows' frames cannot place is
# skipped and counted ("particles_set_row" / "particles_frames"), as is one
# whose object's session-map value is not an InstanceId ("particles_iid").

vfx_feed_native = 0
_VFX_SKIPS = ("hit_vfx_set_row", "hit_vfx_frames", "shockwaves_set_row",
              "shockwaves_frames", "warp_in_set_row", "warp_in_frames",
              "explosion_set_row", "explosion_frames", "particles_set_row",
              "particles_frames", "particles_iid", "view_row")
_vfx_skips = dict.fromkeys(_VFX_SKIPS, 0)


def reset_vfx_feed_counts() -> None:
    global vfx_feed_native
    vfx_feed_native = 0
    for k in _VFX_SKIPS:
        _vfx_skips[k] = 0
    _h.vfx_take_explosion_skips()


def _vfx_ctx(skips):
    """The feeds' frame context: the viewed set's handle (-1 none) and the
    render origin (the frames are the Set rows')."""
    fr = _frames()
    _view, vh = _view_handle(fr, skips, "vfx feed")
    return {"view": vh, "origin": fr.render_origin()}


def vfx_feed() -> bool:
    """This frame's hit-VFX, shockwave, warp-in flash and particle-emitter
    feeds, built natively from the VFX tables and the particle registry and
    pushed: True. False only when host_io has no native module (nothing is
    pushed)."""
    global vfx_feed_native
    if _feed_ready() is None:
        return False
    ctx = _vfx_ctx(_vfx_skips)
    skipped = _h.vfx_feed(ctx)
    if skipped:
        _count_skips(_vfx_skips, skipped, "vfx feed")
    skipped = _h.particles_feed(ctx)
    if skipped:
        _count_skips(_vfx_skips, skipped, "vfx feed")
    vfx_feed_native += 1
    return True


def vfx_feeds_debug() -> tuple:
    """TEST-ONLY: (shockwaves, warp_in_flashes, warp_in_params, hit_vfx,
    explosion_lights) as host_loop's deleted builders returned them, in
    doubles, for this frame's view (the R10 observer)."""
    _require_live()
    return _h.vfx_feeds_debug(_vfx_ctx({}))


def particles_feed_debug() -> list:
    """TEST-ONLY: the particle emitters as host_loop's deleted
    _build_particle_render_data returned them (one dict per emitter, world
    positions in render space), in doubles, for this frame's view (the R10
    observer)."""
    _require_live()
    return _h.particles_feed_debug(_vfx_ctx({}))


def vfx_feed_counts() -> dict:
    """Since the last reset(): {"native": frames pushed, "skips": {reason:
    entries skipped}} (every reason, zeros included)."""
    return {"native": vfx_feed_native, "skips": dict(_vfx_skips)}


# ── The per-step scan (phase 3: shared by K4 and K3) ────────────────────────
#
# native/src/combat/include/dauntless/combat/step_scan.h is the contract.
# host_loop calls step_scan() once, at the top of `cb.eligibility` (spec
# 2026-11-01 §4.1; ruling A3: K3 reuses it). The scan takes no list (native
# App layer Stage 11+12 Task B2, spec 2026-11-20 §5.2 B2): it reads the
# tick's Ships roster, read ONCE per tick where the host takes the tick's
# ship list (tick_ships: the list and the native handles from one walk), so
# a ship that leaves or joins a set later in the tick is scanned as the
# tick's list has it (R7, tests/unit/test_step_scan_vectors.py). With no
# read held (no list point since the step ended, or a test's mirror wipe)
# step_scan reads it then. The binding fills the native ship-handle array
# in roster order and returns the distinct sets in play. Their frames are
# the Set rows' (frames_table.h; native App layer Stage 11+12 Task A3,
# ruling 9): written by push_set_frame at every input of frames.frame_of
# (SetName, mark_mapped, registration, resolve.reset_cache), so nothing is
# resolved or sent per step. A ship the scan cannot represent (no Object
# row, a stale one, no real IsDead, not a ShipClass, listed again, an
# unnameable set) is LEFT OUT of it, counted per ship in
# counts()["scan_excluded"] and logged once per reason: never the whole
# step (Stage 3b spec 2026-11-13 §4.6; our design). An instance attribute
# or a class override is not looked for (the Appc contract, Mark
# 2026-11-13).

#: What each step-scan exclusion means, for its one log line.
_SCAN_EXCLUDED_TEXT = {
    "no_row": "a ship in ships_list has no mirror row",
    "stale": "a ship in ships_list names a freed mirror row",
    "is_dead": "a ship in ships_list has no real IsDead",
    "not_ship": "an entry of ships_list is not a ShipClass",
    "duplicate": "a ship is listed twice in ships_list (the first kept)",
    "set": "a ship in ships_list is in a set the mirror cannot name",
}


class _StepScan:
    """One step's scan, as K4 and K3 read it: `ships` (the tick's roster
    read it scanned: K4's indices are into it),
    `ok` (True: the scan is always usable), `sets` (Set handles in play)
    and `serial` (the native scan's, combat_step_serial: the drivers
    re-scan when the native state has been scanned since). `k4_fresh` is
    True until K4 has used it."""

    __slots__ = ("ships", "ok", "sets", "k4_fresh", "serial")

    def __init__(self, ships) -> None:
        self.ships = ships
        self.serial = -1
        self.ok = False
        self.sets = []
        self.k4_fresh = True


_step = None
#: The tick's Ships roster read (tick_ships), held until the step ends
#: (clear_step), with its handles natively (combat_step_roster_held).
_tick_ships = None
_frames_mod = None


def _frames():
    global _frames_mod
    if _frames_mod is None:
        from engine.systems import frames
        _frames_mod = frames
    return _frames_mod


def tick_ships() -> list:
    """THE tick's ship list (host_loop's list point, once per tick): the
    Ships roster read once (iter_ships' order, rocks included, a ship once
    per identifier; the same walk as host_loop._all_ships_for_tick), its
    handles held natively for this step's scan (combat_step_roster). A new
    list."""
    global _tick_ships
    _tick_ships = _h.combat_step_roster()
    return _tick_ships


def step_scan() -> _StepScan:
    """Scan the tick's Ships roster read (tick_ships; read now when none is
    held) into the native step state; returns the _StepScan K4 and K3 read.
    A ship the scan leaves out is counted (scan_excluded) and its reason
    logged once. The sets' frames are their rows' (a set whose frame_of
    raised at its door is unresolved: a compare that needs it is the
    kernels' `frame` refusal)."""
    global _step
    _require_live()
    ships = _tick_ships
    if ships is None or not _h.combat_step_roster_held():
        ships = tick_ships()
    # A step boundary: K3 (and the kernels after it) read fresh part slots.
    resolve_stale_part_slots(ships)
    st = _StepScan(ships)
    _step = st
    # The torpedo table is made current BEFORE the native scan reads the
    # rows, so every torpedo's set (and its target's and source's) is
    # framed now.
    _k3_table_current()
    sets, fresh = _h.combat_step_scan(_kind("Object"), _KIND_SHIFT)
    for why in fresh:
        _log_once(("scan_excluded", why), "torpedoes and eligibility: %s "
                  "-- that ship is left out of the step (scan_excluded %s)"
                  % (_SCAN_EXCLUDED_TEXT.get(why, why), why))
    st.ok = True
    st.sets = sets
    st.serial = _h.combat_step_serial()
    return st


def _current_scan() -> _StepScan:
    """This step's scan, re-taken when there is none or the native state
    was scanned since (its serial)."""
    st = _step
    if st is None or st.serial != _h.combat_step_serial():
        st = step_scan()
    return st


def clear_step() -> None:
    """The combat step is over (host_loop._advance_combat_step's finally) or
    the mission is being swapped: drop the step's scan and the tick's
    roster read, so its list does not outlive the step (it would delay
    every ship's finalizer), and empty the native step state, so nothing
    later reads it as current."""
    global _step, _tick_ships
    if _step is not None or _tick_ships is not None:
        _step = None
        _tick_ships = None
        if available():
            _h.combat_step_reset()


# ── K4: damage eligibility (phase 3) ────────────────────────────────────────
#
# native/src/combat/include/dauntless/combat/k4_eligibility.h is the contract.
# damage_eligibility.update resolves the player as it always has, then calls
# k4_update, which always decides (Stage 3b spec 2026-11-13 §4.4): the kernel
# returns the indices of the ships the selection (tests/helpers/oracle_k4.py,
# select_eligible, the frozen oracle) would add after the player, and this
# builds the same id set. What it cannot decide -- a player with no mirror row
# (`player`), a non-finite radius, position or score, a set with no frame or an
# unnameable one -- is a counted refusal (counts()["k4_refusals"], logged once)
# whose outcome is NO ship eligible this step: hull only (our design, the
# do-nothing outcome). A ship the step scan left out is never eligible.
# damage_eligibility's DEFAULT_MAX_ELIGIBLE and weights are read at each call.

#: The driver's own refusals (the kernel counts the rest: k4_eligibility.h
#: K4Refusal), summed into counts()["k4_refusals"].
_K4_PY_REFUSALS = ("player", "frame")
_k4_refusals_py = dict.fromkeys(_K4_PY_REFUSALS, 0)
#: What each K4 refusal means, for its one log line.
_K4_REFUSAL_TEXT = {
    "player": "the player has no mirror row",
    "nonfinite": "a ship's radius, position or score is not finite",
    "frame": "a set it must compare has no frame",
    "set": "a set it must compare has no mirror row",
}
_k4_de = None
_K4_EXACT = float(2 ** 53)
#: The Object rows k4_update last marked eligible (obj_eligible = 1; native
#: App layer Stage 9+10 Task A1, spec 2026-11-19 §4.2 A1; our design): the
#: rows the next verdict, a refusal or damage_eligibility.reset() clears.
_k4_marked: list = []


def k4_snapshot_stock(de_module) -> None:
    """Called by engine.appc.damage_eligibility once it is defined: the
    module k4_update reads its cap (DEFAULT_MAX_ELIGIBLE) and weights
    from."""
    global _k4_de
    _k4_de = de_module


def _k4_weight(w):
    """A weight as the double Python's `w * x` uses, or None (not a float or
    an int a double holds exactly)."""
    t = type(w)
    if t is float:
        return w
    if t is int and -_K4_EXACT <= w <= _K4_EXACT:
        return float(w)
    return None


def _k4_player_frame(st, player) -> bool:
    """A player outside ships_list may sit in a set the scan never met: it
    joins the step's sets (K3's view offsets cover it too, _K3Context), or
    False when that set's frame is unresolved (frames.frame_of raised at
    its door), and K4 refuses (`frame`), as it did when the set's frame
    could not be added to the step's table. A set the scan met is the
    kernel's to refuse. Its set is read through the descriptor: the row's
    handle (C-owned since Stage 7d Task 5), a -2 from the keep, a row-less
    object's dict."""
    h = _slot_of(player.GetContainingSet() if player is not None else None)
    if h is None or h in st.sets or (h >> _KIND_SHIFT) != _kind("Set"):
        return True
    try:
        sys_id = _h.frame_of_set(h)[0]
    except ValueError:
        sys_id = None   # no live row: the kernel's own refusal (set)
    if sys_id == FRAME_UNRESOLVED:
        return False
    st.sets.append(h)
    return True


def _k4_refused(why: str) -> None:
    """The kernel refused (or the driver did): nothing eligible, hull only.
    `why` is logged the first time it is counted."""
    _log_once(("k4_refusal", why), "damage eligibility: %s -- no ship's "
              "subsystems are eligible this step, hull only (k4_refusal %s)"
              % (_K4_REFUSAL_TEXT.get(why, why), why))


def _k4_mark(handles) -> None:
    """K4's verdict onto the rows (Stage 9+10 Task A1): obj_eligible 0 on
    each row marked before and not now, then 1 on each of `handles` (Object
    row handles, in the stored set). A row freed since its mark (its ship
    collected, or a test's forget_rows) raises ValueError and is skipped:
    there is nothing left to clear."""
    fid = _fid("obj_eligible")
    keep = set(handles)
    for h in _k4_marked:
        if h not in keep:
            try:
                _h.combat_set_i(h, fid, 0)
            except ValueError:
                pass
    for h in handles:
        _h.combat_set_i(h, fid, 1)
    _k4_marked[:] = handles


def k4_clear_marks() -> None:
    """Every row k4_update marked eligible back to 0
    (damage_eligibility.reset: the stored set is empty)."""
    if _k4_marked:
        _k4_mark(())


def k4_update(player, ships) -> None:
    """damage_eligibility.update's body through K4: the eligible set is
    always stored (counts()["k4_runs"]); a refusal stores the empty set.
    The kernel decides over the step's scan (the tick's Ships roster read,
    Stage 11+12 Task B2), so `ships` -- the caller's list, in the host the
    same read -- is not read here; it is K4's frozen oracle's input
    (tests/helpers/oracle_k4.install)."""
    _require_live()
    if _k4_de is None:
        from engine.appc import damage_eligibility  # noqa: F401 (snapshot)
    de = _k4_de
    # A scan K4 has already used is re-taken (of the same held read).
    st = _step
    if st is None or not st.k4_fresh:
        st = step_scan()
    else:
        st = _current_scan()
    st.k4_fresh = False
    why = None
    if player is None:
        ph = REF_NONE
    else:
        ph = slot(player)
        if ph is None:
            why = "player"
        elif not _k4_player_frame(st, player):
            why = "frame"
    if why is not None:
        _k4_refusals_py[why] += 1
        _k4_refused(why)
        de.set_current(frozenset())
        k4_clear_marks()
        return
    max_count = de.DEFAULT_MAX_ELIGIBLE
    pw, sw = _k4_weight(de.PROX_WEIGHT), _k4_weight(de.SIZE_WEIGHT)
    if type(max_count) is not int or pw is None or sw is None:
        # Our own module's constants: a value no stock code can produce.
        raise TypeError("damage_eligibility: max_count must be an int and "
                        "the weights plain numbers (K4)")
    # `len(eligible) >= max_count`: any value past the list's length (or
    # below 0) decides the same as this clamp.
    max_count = max(-1, min(max_count, 1 << 62))
    try:
        idx, fresh = _h.combat_k4_eligible(ph, max_count, pw, sw)
    finally:
        # Raise or not (the compute is released: Stage 11+12 Task B2), so
        # the timer never carries a call into the next one's row.
        _compute_taken(4)
    if fresh is not None:
        _k4_refused(fresh)
    if idx is None:             # refused (counted by the kernel)
        de.set_current(frozenset())
        k4_clear_marks()
        return
    ids = set()
    marks = []
    if player is not None:
        ids.add(id(player))
        marks.append(ph)
    scanned = st.ships
    for i in idx:
        ship = scanned[i]
        ids.add(id(ship))
        h = slot(ship)
        if h is not None:
            marks.append(h)
    de.set_current(ids)
    _k4_mark(marks)

# ── K3: the native torpedo kernel's driver (phase 3) ────────────────────────
#
# native/src/combat/include/dauntless/combat/k3_projectiles.h is the contract.
# projectiles.update_all (`_active` not empty) calls run_k3: the
# kernel walks update_all's decision steps 0-3 over the torpedo table and this
# step's scan (the one `cb.eligibility` took for the same ships_list) in ONE
# call that returns DONE, which this applies: the write log into the
# torpedoes' Python attributes (not pushed back: the row already holds every
# value; Stage 3c moves this write-back), the hits built with Python's object
# identities, expire() in the kernel's order, then the hits' damage in one
# post-walk batch. No Python runs inside the session (Stage 3b spec
# 2026-11-13 §4.1): what the kernel cannot decide is a counted refusal
# (counts()["k3_refusals"], each reason logged once) with its stated
# outcome -- the torpedo flies on with no hit test, is not stepped, or (a hit
# the damage chain refuses) is spent without its hit (k3_projectiles.h
# REFUSALS). No whole-step stand-down is left: a plain `_active` list, a
# plain `ship_instances` mapping, the audit and a stale scan all run the
# kernel (§4.6).
#
# WHAT K3 STANDS IN FOR: update_all's decision steps and the module
# functions, constants and Torpedo / ship methods they call, computed from
# the mirror. A module function, constant or class method patched since is
# NOT obeyed (the Appc contract); a constant reaches the kernel when it is
# pushed (push_globals, configure). The static guard that no ENGINE class
# overrides a stood-in method is tests/unit/test_native_k3_override_guard.py.

# The key of the iids table the K3 kernel holds (it keeps its own, apart from
# K2's): as _k2_iids_sent.
_k3_iids_sent = [_K2_UNSENT, -1]
_k3_proj = None
# Sets whose view offset raised in _K3Context (omitted from the context),
# counts()["k3_view_offset_skips"].
_k3_view_skips = [0]

#: What each K3 refusal means, for its one log line.
_K3_REFUSAL_TEXT = {
    "table": "an _active entry has no torpedo row (a repeat or a "
             "non-Torpedo) -- not stepped",
    "unrepresentable": "a torpedo field the mirror cannot hold -- not "
                       "stepped",
    "torpedo_xform": "a torpedo with no live transform -- not stepped",
    "stale_ref": "a torpedo's target, source or set has no mirror row -- "
                 "it flies on, no hit test",
    "ship_cache": "a ship whose position or bound the mirror cannot read -- "
                  "never hit",
    "frame": "a set with no frame -- the torpedo flies on, no hit test",
    "steer_point": "a steer point the mirror cannot compute -- the torpedo "
                   "flies on, no hit test",
    "guide": "a guide the mirror cannot decide (its target left out of the "
             "step) -- the torpedo flies on, no hit test",
    "shields_block": "a target's shields the mirror cannot read -- the "
                     "torpedo flies on, no hit test",
    "bubble": "a shield bubble the mirror cannot intersect -- the torpedo "
              "flies on, no hit test",
    "resolve_hit": "a hit point the mirror cannot resolve -- the torpedo "
                   "flies on, no hit test",
    "hit_context": "the step's damage context cannot be represented -- the "
                   "hit is not applied, the torpedo spent",
    "hit_unrepresentable": "a hit on a ship the mirror cannot name whole -- "
                           "not applied, the torpedo spent",
    "hit_fallback": "a hit the native damage chain cannot apply -- not "
                    "applied, the torpedo spent",
}


def k3_snapshot_stock() -> None:
    """Called by host_loop right after k2_snapshot_stock (projectiles is
    imported by then): the module run_k3 drives."""
    global _k3_proj
    _k3_proj = importlib.import_module("engine.appc.projectiles")


def _k3_log_refusals(names) -> None:
    """The K3 refusals counted for the first time: one line each."""
    for name in names:
        _log_once(("k3_refusal", name), "torpedoes: %s (k3_refusal %s)"
                  % (_K3_REFUSAL_TEXT.get(name, name), name))


class _K3Context(_K2Context):
    """K3's per-step context: K2's, with a view offset for EVERY set of the
    step scan and for -1 (no set), not only the viewing set's, so a hit on
    a ship with an instance in any set is resolved natively (Stage 3b spec
    §4.3). Read at begin: no Python runs mid-walk."""

    __slots__ = ("scan",)

    def __init__(self, ship_instances, scan) -> None:
        super().__init__(ship_instances, _k3_iids_sent)
        self.scan = scan

    def _view_delta(self, d) -> None:
        if not self.iids:
            return
        frames = _frames()
        offsets = {REF_NONE: None}
        for h in self.scan.sets:
            pSet = _h.combat_row_object(h)
            if pSet is None:
                continue
            try:
                offsets[h] = frames.view_offset(pSet)
            except Exception:
                # Omitted: a hit on a ship with an instance in this set is
                # the resolve_hit refusal (the torpedo flies on). Counted.
                _k3_view_skips[0] += 1
                _log_once(("k3_view_offset", "skipped"),
                          "torpedoes: a set's view offset raised -- hits "
                          "there with an instance are refused "
                          "(k3_view_offset_skips)")
        d["view_offsets"] = offsets


def run_k3(dt, all_ships, ship_instances) -> list:
    """projectiles.update_all's body through K3: always the (empty) `hits`
    list -- the step's hits are applied here, after the expiries. The
    torpedoes are hit-tested against the step's scan (the tick's Ships
    roster read, Stage 11+12 Task B2); `all_ships` is not read.

    EXCEPTIONS. Exceptions propagate exactly as today (`cb.projectiles` is
    only a profiler scope). The kernel walk runs no Python, so nothing can
    raise inside the session but a protocol error, which abandons it; an
    exception from expire() (an ET_TORPEDO_EXITED_SET handler) comes after
    every write was applied, as in Python."""
    _require_live()
    drain()                     # a session start (ruling R2)
    if _k3_proj is None:
        k3_snapshot_stock()
    st = _current_scan()
    _k3_table_current()
    plain = (ship_instances is not None
             and type(ship_instances) is not _tracked_instances())
    cx = _K3Context(None if plain else ship_instances, st)
    ctx = cx.delta()
    if plain:
        # A plain mapping (a test's): its table is built and sent every
        # step, and the key reads unsent, as K2's.
        ctx["iids"] = _iids_table(ship_instances)
        cx.iids = ctx["iids"]
        cx._view_delta(ctx)
    ctx["trace"] = _k2_host_io._h is not None
    ctx["n_active"] = len(_k3_proj._active)
    ctx["scan_serial"] = st.serial
    now_, use_memo, drift = _k1_clocks()
    # Everything the walk needs is made BEFORE begin: from begin on, only
    # _k3_walk's try (which abandons) may raise, or the session leaks and
    # every later begin throws.
    walk = _K1Walk()
    _h.combat_k3_begin(dt, (now_, drift), use_memo, ctx)
    if plain:
        _k3_iids_sent[:] = [_K2_UNSENT, -1]
    else:
        cx.commit()             # begin took the context
    return _k3_walk(ship_instances, walk)


def _k3_walk(ship_instances, walk) -> list:
    """DONE's Python side. The kernel already wrote every stepped torpedo's
    owned fields, its position and its incoming-torpedo scan velocity (Stage
    3c §3.1, §3.3): left here are the expiries (expire() runs Python: set
    removal and ET_TORPEDO_EXITED_SET), then the hits, applied natively in
    one batch after them (K3M §A6)."""
    try:
        rec = _h.combat_k3_next()
        _h.combat_k3_end()
    except BaseException:
        if _h.combat_k3_open():
            _h.combat_k3_abandon()
        raise
    finally:
        _compute_taken(3)
    _kind, _writes, expired, hits, fresh = rec
    if fresh:
        _k3_log_refusals(fresh)
    # Every handle to its object BEFORE any expire(): `_active.remove` drops
    # the torpedo's row (and its registry entry).
    expiring = _h.torpedo_rows_objects(expired)
    expire = _k3_proj.expire
    for t in expiring:
        expire(t)
    if hits:
        _k3_apply_hits(ship_instances, walk)
    return []


# ── Native damage: the class rules (spec 2026-11-02-native-damage §4.2) ─────
#
# The native hit and condition chain (damage.h) stand in for the stock
# methods. A row's class flags say which stock rules apply, by what the
# class IS (the Appc contract, Stage 3b spec §4.2; a class's overrides of
# the names the chain stands in for are not obeyed): dmg_class the leaf
# (ShipSubsystem's) or aggregate (WeaponSystem's) predicates (every
# Subsystem row is a ShipSubsystem's: register raises for any other class,
# Stage 3e); the hit's is_ship_class 1 for a ShipClass, 0 for anything else
# (no ship rules: damage.h THE SHIP RULES, C runtime phase 2 Task 12; the
# kernels K2/K3 refuse such a target). Only ShipSubsystem and WeaponSystem define
# the predicates. No instance attribute is looked for either (Stage 3d spec
# §4.3, the Appc contract: the instance-patch gate is deleted).

_dmg_stock = None
_dmg_classes: dict = {}


def _dmg_snapshot() -> dict:
    """The stock classes the class flags are read against, imported once."""
    global _dmg_stock
    if _dmg_stock is None:
        from engine.appc.weapon_subsystems import WeaponSystem
        _dmg_stock = {"aggregate": WeaponSystem}
    return _dmg_stock


def damage_snapshot_stock() -> None:
    """host_loop, beside k3_snapshot_stock: import the stock classes the
    damage class flags are read against."""
    _dmg_snapshot()


def _dmg_class(cls) -> int:
    """dmg_class for a ShipSubsystem class: DMG_LEAF or DMG_AGGREGATE
    (cached per class until reset())."""
    hit = _dmg_classes.get(("sub", cls))
    if hit is None:
        hit = _dmg_classes[("sub", cls)] = _dmg_class_of(cls)
    return hit


def _dmg_class_of(cls) -> int:
    st = _dmg_snapshot()
    return DMG_AGGREGATE if issubclass(cls, st["aggregate"]) else DMG_LEAF


# ── Native damage: the callers (spec 2026-11-02-native-damage §3 goal 4) ─────
#
# Every NON-kernel caller of the hit and the condition chain runs the
# native one (damage.h) through these, synchronously: the
# hit (combat.apply_hit: collisions, AddDamage and the death cascade, the
# death splash at its SPLASH delivery, scenery contact, direct calls), the
# DamageSystem (radiation, the SDK), the condition write (SetCondition,
# SetConditionPercentage, DestroySystem, repairs, severance) and
# SetMaxCondition (Stage 3d). Each returns True when the native chain did
# it, False when the caller must run its Python body (a hit on a class the
# chain has no port for, an object the mirror cannot name, a value it cannot
# hold --
# the native call then changed nothing). The rows own every value the chain
# writes (Stage 3d): the binding queues the entries holding their objects,
# resolved through an applier context installed here (damage.h, Held; the
# bindings' damage_append_entries).
#
# REFUSED CALLS, COUNTED (Stage 3d spec §4.4; our design). A refused
# condition write or SetMaxCondition is counted by reason in
# damage_python_calls(): `unrepresentable` (a value or reference the chain
# cannot hold); it has no Python body (C runtime phase 2 Task 9): its C
# caller raises the value's float() error. A HIT has no Python body either
# (Task 12 deleted combat._apply_hit): THE DAMAGE ENTRY (the
# combat_apply_hit binding) takes every target -- a debris chunk or a
# torpedo first (row-less by design: the hit's report alone), then the
# Object row, a ShipClass's or any other class's (THE SHIP RULES, damage.h)
# -- and raises what the deleted body raised (None, float()'s error) or a
# RuntimeError naming a case the native hit cannot answer. The `class` and
# `by_design` reasons went with the Python bodies (a DamageSystem on an
# object that is no ShipSubsystem answers False, uncounted: DamageableObject.
# DamageSystem's C body writes it, death_native.h THE CONDITION WRITE). The
# fast entry's
# None (the reused context already installed by an enclosing call) retries
# with a fresh context (_dmg_fresh_context), as the deleted Python steps
# did. A call made before configure() raises (_require_live; configure()
# runs before the first load, Stage 7a). Every reason reads 0 in stock
# play.
#
# A ROW-LESS TARGET (the ship or subsystem has no row of its kind, and is no
# row-less type: only a test's forget_rows or an unregistered fake since
# _drop went) is a refusal, not a Python body (native App layer Stage 3e
# Task 6, spec §4; our design): the call does nothing, counted
# damage_refusals()["no_row"] and logged once.
#
# OFF THE MAIN THREAD (Stage 3d final review I1; our design). A call made
# on a thread other than the main one (an SDK finaliser, a mod's thread)
# never touches the mirror there: a released compute (THE GIL RELEASE in
# the bindings) may be writing the same rows, and the reused applier
# context is process-wide. Checked after _require_live and before the context
# is made, the whole call is queued for the main thread's drain (keyed on
# the subsystem, the ship for a hit, so a call aimed at a collected object
# is dropped, as is everything pending at forget_rows), counted `off_main`,
# and answers True: the caller's Python body does NOT run on the thread.
# It could not run there correctly: its owned writes queue while its owned
# reads see the row, so the threshold state machine would fall out of
# step. The drain replays the caller (its C function, never a patch) on the
# main thread. Two C callers queue themselves WHOLE through _dmg_defer
# before any write (checkpoint A sweep A10; Ruling CPA-17 OD-T1):
# DamageableObject.DestroySystem (keyed on the subsystem: the condition
# write and the destroyed flag together) and DamageableObject.AddDamage
# (keyed on the object: the hole and the hit together), each counted
# `off_main` once.

_dmg_counts = {"hits": 0, "conditions": 0, "damage_systems": 0,
               "fallbacks": 0}
_dmg_python = {"unrepresentable": 0, "off_main": 0}
_dmg_refusals = {"no_row": 0}


def damage_python_calls() -> dict:
    """Since the last reset(): the non-kernel damage calls that did not take
    the native chain directly, by reason (REFUSED CALLS, COUNTED). An
    `unrepresentable` call was refused (its caller raises float()'s
    error); an `off_main` one was deferred to the drain (OFF THE MAIN
    THREAD). A call before configure() is not counted."""
    return dict(_dmg_python)


def damage_refusals() -> dict:
    """Since the last reset(): the non-kernel damage calls refused with no
    Python body (A ROW-LESS TARGET), by reason, every reason present:
    {"no_row": calls on a ship or subsystem with no row}. 0 in stock."""
    return dict(_dmg_refusals)


def _dmg_no_row(what: str, *_targets) -> bool:
    """A ROW-LESS TARGET: count it, say so once; True, so the caller runs
    nothing (the call does nothing)."""
    _dmg_refusals["no_row"] += 1
    _log_once(("dmg-no-row", what),
              "damage: refused a %s on an object with no mirror row "
              "(damage_refusals no_row): it does nothing" % what)
    return True


def _dmg_refused(reason: str, what: str = "call", *_targets) -> bool:
    """Count a refused call under `reason` (and the aggregate `fallbacks`);
    False, for the caller to raise float()'s error. `no_row` is A ROW-LESS
    TARGET instead (True: nothing runs)."""
    if reason == "no_row":
        return _dmg_no_row(what)
    _dmg_counts["fallbacks"] += 1
    _dmg_python[reason] += 1
    return False


def _dmg_defer(obj, replay, arg) -> bool:
    """OFF THE MAIN THREAD: queue the whole call for the main thread's drain
    (keyed on `obj`, so a call aimed at a collected object is dropped),
    count it `off_main`; True, so the caller does not run its Python body
    on this thread."""
    _queue_push(obj, replay, arg, "dmg")
    _dmg_python["off_main"] += 1
    return True


def _replay_apply_hit(_ship, arg) -> None:
    """The drain's replay of an off-main hit: combat.apply_hit, the caller,
    whole (THE DAMAGE ENTRY)."""
    from engine.appc import combat
    args, kwargs = arg
    combat.apply_hit(*args, **kwargs)


def _replay_set_condition(sub, arg) -> None:
    """The drain's replay of an off-main condition write: the condition
    write's C function (C runtime phase 2 Task 9; never a patch)."""
    _h.subsystem_set_condition(sub, *arg)


def _replay_damage_system(sub, arg) -> None:
    """The drain's replay of an off-main DamageSystem: the caller,
    DamageableObject.DamageSystem (the class's)."""
    from engine.appc.objects import DamageableObject
    ship, amount, source = arg
    DamageableObject.DamageSystem(ship, sub, amount, source)


def _replay_set_max_condition(sub, value) -> None:
    """The drain's replay of an off-main SetMaxCondition: its C function
    (C runtime phase 2 Task 9; never a patch)."""
    _h.subsystem_set_max_condition(sub, value)


def _replay_destroy_system(sub, ship) -> None:
    """The drain's replay of an off-main DestroySystem, whole (the condition
    write and the destroyed flag; Ruling CPA-17): the caller,
    DamageableObject.DestroySystem (the class's C method)."""
    from engine.appc.objects import DamageableObject
    DamageableObject.DestroySystem(ship, sub)


def _replay_add_damage(ship, arg) -> None:
    """The drain's replay of an off-main AddDamage, whole (the hole and the
    hit together; Ruling CPA-17 OD-T1, the fifth F-5 path): the caller,
    DamageableObject.AddDamage (the class's C method)."""
    from engine.appc.objects import DamageableObject
    DamageableObject.AddDamage(ship, *arg)


def damage_counts() -> dict:
    """Since the last reset(): the native hits, condition writes and
    DamageSystem calls, and the calls handed back to Python (a native
    call's fallback). `conditions` counts the condition writes made
    through set_condition (a SetCondition from Python); the
    native subsystem stage's repair writes (subsystem_step.h THE REPAIR
    PIECE) call damage.h's set_condition directly and are not counted.
    set_max_condition's successes are not counted; its refusals add to
    `fallbacks` (with their reason in damage_python_calls). An off-main
    call deferred to the drain counts nothing here until its replay."""
    return dict(_dmg_counts)


def _dmg_handle(obj, kind: str):
    """`obj`'s row handle when it is a registered row of `kind`, -1 for None,
    else None (the native chain cannot name it)."""
    if obj is None:
        return REF_NONE
    h = _slot_of(obj)
    if h is None or (h >> _KIND_SHIFT) != _kind(kind):
        return None
    return h


def _dmg_held(obj) -> int:
    """An H operand's handle (damage.h, Held): -1 None, the row of a
    registered object, -2 one the mirror cannot name (its object is still
    the one the entry holds)."""
    if obj is None:
        return REF_NONE
    h = _slot_of(obj)
    return REF_UNREPRESENTABLE if h is None else h


#: The one applier context the native damage calls reuse (_dmg_context).
_dmg_ctx = [None]


def _dmg_context() -> tuple:
    """The native damage calls' applier context (the resolver of their
    entries' operands), made once and reused (each call used to make its
    own _K1Walk's): rebuilt after reset(). Its pins are emptied after every
    call (_dmg_call; the binding's THE FAST DAMAGE ENTRIES), so between
    calls it holds nothing alive and each call resolves its handles afresh,
    as a fresh walk did."""
    ctx = _dmg_ctx[0]
    if ctx is None:
        ctx = _dmg_ctx[0] = _applier_context(_K1Walk())
    return ctx


def _dmg_call(fn, *args) -> "bool | str":
    """`fn(*args)` (a native damage binding) under the reused applier
    context (the previous one restored: a K1/K2 session's), its pins
    emptied after. Passes the binding's answer through: True (done),
    False, or a refusal's reason str (damage_python_calls' key). A call made while it is already installed (an enclosing
    native call's) gets a fresh one of its own."""
    ctx = _dmg_context()
    prev = _h.combat_set_applier(ctx)
    if prev is ctx:
        _h.combat_set_applier(_applier_context(_K1Walk()))
        try:
            return fn(*args)
        finally:
            _h.combat_set_applier(prev)
    try:
        return fn(*args)
    finally:
        _h.combat_set_applier(prev)
        ctx[0].clear()


def _dmg_point(p):
    """A TGPoint3 as three floats (float() of each, as effect_queue._xyz),
    or None."""
    if p is None:
        return None
    return (float(p.x), float(p.y), float(p.z))


def apply_hit(ship, damage, hit_point, source, *, normal=None,
              ship_instances=None, weapon_type=None, hardpoint_weapon=None,
              payload_template=None, splash_radius=None, damage_hull=True,
              bypass_shields=False, shield_point=None, hit_tangent=None,
              decal_radius=None, decal_dent=0.0, single_impact=False,
              shield_radius=None) -> bool:
    """combat.apply_hit's hit, natively (THE DAMAGE ENTRY; True). The values
    the native hit takes as given are computed here as the deleted
    combat._apply_hit computed them: R_hit (weapon_splash_radius, the
    splash_radius override), the player, the cheats, each operand's
    float()/bool() (whose errors raise, as there). A hit with no point
    raises the AttributeError the deleted body raised on a ship; a target
    with no row that is no row-less type is A ROW-LESS TARGET (nothing
    runs). A player with no row is damage.h's kPlayerNoRow rule.

    A call before configure() raises (_require_live; configure() runs
    before the first load, Stage 7a); off the main thread the call is
    deferred (OFF THE MAIN THREAD)."""
    _require_live()
    if _off_main():
        return _dmg_defer(ship, _replay_apply_hit, (
            (ship, damage, hit_point, source),
            dict(normal=normal, ship_instances=ship_instances,
                 weapon_type=weapon_type, hardpoint_weapon=hardpoint_weapon,
                 payload_template=payload_template,
                 splash_radius=splash_radius, damage_hull=damage_hull,
                 bypass_shields=bypass_shields, shield_point=shield_point,
                 hit_tangent=hit_tangent, decal_radius=decal_radius,
                 decal_dent=decal_dent, single_impact=single_impact,
                 shield_radius=shield_radius)))
    if hit_point is None:
        raise AttributeError("'NoneType' object has no attribute 'x' "
                             "(combat.apply_hit: hit_point is None)")
    import App
    from engine.appc import combat
    import engine.dev_combat_cheats as cheats
    try:
        game = (App.Game_GetCurrentGame()
                if hasattr(App, "Game_GetCurrentGame") else None)
        player = (game.GetPlayer()
                  if game is not None and hasattr(game, "GetPlayer")
                  else None)
    except Exception:
        player = None
    source_h = _dmg_handle(source, "Object")
    if source_h is None:
        source_h = REF_UNREPRESENTABLE
    player_h = _dmg_handle(player, "Object")
    if player_h is None:                # damage.h kPlayerNoRow
        player_h = REF_UNREPRESENTABLE if source is player else _PLAYER_NO_ROW
    r_hit = combat.weapon_splash_radius(hardpoint_weapon, payload_template)
    if splash_radius is not None:
        r_hit = float(splash_radius)
    done = _dmg_call(
        _h.combat_apply_hit, ship, source, source_h, float(damage),
        _dmg_point(hit_point), _dmg_point(normal), float(r_hit),
        bool(damage_hull), bool(bypass_shields), _dmg_point(shield_point),
        shield_point is not None and shield_point is hit_point,
        _dmg_point(hit_tangent),
        None if decal_radius is None else float(decal_radius),
        float(decal_dent), bool(single_impact),
        None if shield_radius is None else float(shield_radius),
        _effect_queue._HIT_WEAPON_CODES.get(weapon_type,
                                            _effect_queue.HIT_WEAPON_NONE),
        int(combat._WEAPON_TYPE_IDS.get(
            weapon_type, _effect_queue.WEAPON_HIT_NON_WEAPON)),
        ship_instances is not None, player_h,
        bool(cheats.god_mode_active()),
        bool(cheats.double_player_weapons_active()),
        bool(cheats.disable_npc_shields_active()))
    if done is True:
        _dmg_counts["hits"] += 1
        return True
    return _dmg_no_row("hit")


#: damage.h kPlayerNoRow: a row-less player that is not the hit's source.
_PLAYER_NO_ROW = -3


_dmg_ship_subsystem = [None]


def _ship_subsystem_class():
    """subsystems.ShipSubsystem, imported once (register's Subsystem-row
    check and the DamageSystem entry's isinstance)."""
    cls = _dmg_ship_subsystem[0]
    if cls is None:
        from engine.appc.subsystems import ShipSubsystem
        cls = _dmg_ship_subsystem[0] = ShipSubsystem
    return cls


def _dmg_fresh_context() -> tuple:
    """A fresh applier context for a damage call made while the reused one
    is installed (an enclosing native call's: the entry's resolution ran
    Python that made another condition write), as _dmg_call makes one."""
    return _applier_context(_K1Walk())


def set_condition(sub, value, killer=None, ship=None) -> bool:
    """THE condition write natively (True: done): ShipSubsystem.
    SetCondition's C function and objects.write_condition call it (C runtime
    phase 2 Task 9: there is no Python body behind it). The binding's
    one-call path (THE FAST DAMAGE ENTRIES), its refusal counted by the
    reason it answers (False: `unrepresentable`, a value float() refuses --
    the caller raises float()'s error); a call made while the reused
    context is installed takes a fresh one. Raises before configure()
    (apply_hit); deferred off the main thread (OFF THE MAIN THREAD)."""
    _require_live()
    if _off_main():
        return _dmg_defer(sub, _replay_set_condition, (value, killer, ship))
    done = _h.combat_dmg_set_condition(sub, value, killer, ship,
                                       _dmg_context())
    if done is None:
        done = _h.combat_dmg_set_condition(sub, value, killer, ship,
                                           _dmg_fresh_context())
    if done is True:
        _dmg_counts["conditions"] += 1
        return True
    return _dmg_refused(done, "condition write", ship)


def damage_system(ship, sub, amount: float, source=None) -> bool:
    """DamageableObject.DamageSystem natively, past its None and `amt <= 0`
    returns (`amount` already float()); True: done. The binding's one-call
    path, else (None: the reused context in use) a fresh context. Raises before configure()
    (apply_hit); deferred off the main thread (OFF THE MAIN THREAD)."""
    _require_live()
    if _off_main():
        return _dmg_defer(sub, _replay_damage_system, (ship, amount, source))
    cls = _ship_subsystem_class()
    done = _h.combat_dmg_damage_system(ship, sub, amount, source,
                                       _dmg_context(), cls)
    if done is None:
        done = _h.combat_dmg_damage_system(ship, sub, amount, source,
                                           _dmg_fresh_context(), cls)
    if done is True:
        _dmg_counts["damage_systems"] += 1
        return True
    if done is False:
        # Not a ShipSubsystem: not the chain's (no reason counted since C
        # runtime phase 2 Task 12 deleted `class`); DamageableObject.
        # DamageSystem's C body writes it (death_native.h THE CONDITION
        # WRITE, its refusal branch).
        return False
    return _dmg_refused(done, "DamageSystem", ship)


def set_max_condition(sub, value) -> bool:
    """ShipSubsystem.SetMaxCondition natively (Stage 3d spec §3.4; True:
    done): the condition seeded when at max, the max written, then the
    condition chain's watchers and threshold state (its COND_WATCH /
    SUBSYS_EVENT queued), in one binding call (THE FAST DAMAGE ENTRIES). A
    refusal is counted by its reason (False: the C caller raises float()'s
    error; A ROW-LESS TARGET: nothing runs); the reused context already
    installed takes a fresh one. Not
    counted in damage_counts(). Raises before configure() (apply_hit);
    deferred off the main thread (OFF THE MAIN THREAD)."""
    _require_live()
    if _off_main():
        return _dmg_defer(sub, _replay_set_max_condition, value)
    done = _h.combat_dmg_set_max_condition(sub, value, _dmg_context())
    if done is None:
        done = _h.combat_dmg_set_max_condition(sub, value,
                                               _dmg_fresh_context())
    if done is True:
        return True
    return _dmg_refused(done, "SetMaxCondition")


# ── Native damage in the kernels (spec 2026-11-02-native-damage §3 goal 2;
# Task 4) ───────────────────────────────────────────────────────────────────
#
# K2 applies each damage pulse in its walk (k2_beams.h, THE DAMAGE PULSE; its
# writes reach Python in one batch after the walk, Stage 3b §3.2) and K3 its
# hits after the step's expiries (k3_projectiles.h, THE HITS). What they read
# that the mirror does not hold rides a context (_kdmg_ctx): the player and
# the cheats, the module constants of the arithmetic and the weapon's codes.
#
# NOT OK. The context is "not ok" when the player is an object the mirror
# cannot name, or a constant is not a value the kernel can hold: K2 refuses
# every pulse (pulse_context; the pulse misses), K3 refuses every hit (the
# torpedo flies on; counted k3_refusals). A Python patch of anything the hit
# stands in for -- combat.apply_hit itself included (a test's spy, a mod's) --
# is NOT obeyed (the Appc contract, Stage 3b spec §4.2): tests observe the
# queued HIT_PRESENT / WEAPON_HIT entries instead.
#
# REPRESENTABLE. Per pulse and hit the kernel asks the mirror whether it can
# name the target whole (damage.h dmg_target_representable): a live Object
# row whose mount order, hull and shield generator are each None or a live
# Subsystem row. One it cannot is refused (K2 pulse_unrepresentable; K3's
# reason `unrepresentable`); the non-kernel apply_hit's binding asks the
# same. No instance attribute is looked for -- on the ship, its subsystems
# or the torpedo -- so a patched method is NOT obeyed.


def _kdmg_ctx(weapon: str, ship_instances) -> dict:
    """The kernels' damage context (the binding's k2_pulse_ctx keys) for a
    `weapon` ("phaser" / "torpedo") step: computed exactly as combat.
    apply_hit and the K2 damage pulse read them."""
    import App
    from engine.appc import combat
    from engine.appc.weapon_subsystems import PhaserSystem
    import engine.dev_combat_cheats as cheats
    ok = True
    try:
        game = (App.Game_GetCurrentGame()
                if hasattr(App, "Game_GetCurrentGame") else None)
        player = (game.GetPlayer()
                  if game is not None and hasattr(game, "GetPlayer")
                  else None)
    except Exception:
        player = None
    player_h = _dmg_handle(player, "Object")
    if player_h is None:
        ok, player_h = False, REF_NONE
    scale = _k2_hl.PHASER_INTENSITY_SCALE
    try:
        intensity = tuple(float(x) for x in scale)
        if len(intensity) != 3 or any(
                type(x) not in (int, float) for x in scale):
            raise TypeError
    except (TypeError, ValueError, OverflowError):
        ok, intensity = False, (0.0, 0.0, 0.0)
    radius = combat.PHASER_DEFAULT_DAMAGE_RADIUS
    pp_low = PhaserSystem.PP_LOW
    if (type(radius) not in (int, float) or type(pp_low) is not int):
        ok, radius, pp_low = False, 0.0, 0
    return {
        "ok": ok, "player": player_h,
        "god_mode": bool(cheats.god_mode_active()),
        "double_damage": bool(cheats.double_player_weapons_active()),
        "npc_shields_off": bool(cheats.disable_npc_shields_active()),
        "intensity": intensity, "default_radius": float(radius),
        "pp_low": pp_low,
        "hit_weapon": _effect_queue._HIT_WEAPON_CODES[weapon],
        "weapon_hit_type": int(combat._WEAPON_TYPE_IDS[weapon]),
        "has_instances": ship_instances is not None,
    }


def _k2_pulse_ctx(ship_instances) -> dict:
    """THE DAMAGE PULSE's context for this step. No target list and no
    hand-back list: the kernel asks the mirror about each target
    (REPRESENTABLE), and an instance attribute on a bank is not obeyed."""
    return _kdmg_ctx("phaser", ship_instances)


def _kernel_hits_landed(ship_instances) -> None:
    """A kernel applied hits in its compute since its last record: clear the
    step memo's Python tables before Python reads them (combat.apply_hit
    forgets on every hit; the kernel cleared its own memo, DM H13). Their
    HIT_PRESENT reads each ship row's obj_iid (Stage 9+10 Task D5: no map
    handover)."""
    from engine.core import step_memo
    step_memo.forget_tables()


def _k3_apply_hits(ship_instances, walk) -> None:
    """THE HITS (k3_projectiles.h): host_loop's hit loop, natively, after
    the step's expiries: the kernel's own hits() (the last DONE's). ONE
    binding call: every hit computed (the rows own what it writes, Stage
    3d), then their entries appended; a hit the damage chain refuses is not
    applied (its torpedo is already spent), counted and logged once."""
    pulse = _kdmg_ctx("torpedo", ship_instances)
    prev = _h.combat_set_applier(_applier_context(walk))
    try:
        applied, fresh = _h.combat_k3_apply_hits(pulse)
        if applied:
            _kernel_hits_landed(ship_instances)
    finally:
        _h.combat_set_applier(prev)
        # apply_hits' compute is K3's (released and timed with next()'s):
        # into k3.compute, beside the walk's, never the next session's.
        _compute_taken(3)
    if fresh:
        _k3_log_refusals(fresh)


if available():
    # step_memo.forget() (every hit, the step's forget points, the outermost
    # block's exit) empties the native memo with the Python tables.
    from engine.core import step_memo as _step_memo
    _step_memo.on_forget(_h.combat_memo_clear)
