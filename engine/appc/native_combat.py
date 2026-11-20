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

How a row holds a field. Almost every field is OWNED (the Owned*
descriptors, native App layer Stages 3a-7c): the row is the only copy, a
write pushes and stores nothing in ``__dict__``, and a read comes from the
row, in C for the scalar, point, ref and container kinds (``OwnedField``'s
second base, ``_dauntless_host.OwnedDescr``; Stage 7b, the containers Task
6b). Stage 7c owned the ship's control inputs and AI root and the AI nodes'
fields (spec 2026-11-18-native-app-stage7c-control-ai-fields-design.md),
and deleted the mirrored kinds they used. The 8 left MIRRORED
(``_containing_set``, 7d's, a ``NativeRefField``; the 6 watcher adoption
slots; ``_articulation_leaf``; listed by
``tests/unit/test_mirrored_field_ledger.py``) keep their value in
``__dict__``: a data descriptor with a ``__set__`` and NO ``__get__`` --
reads stay plain instance-dict reads -- pushes each write into the row at
once. A write to one that does not go through ``__set__`` (a direct
``obj.__dict__[...] =``) is NOT seen: such a site calls ``push_field``
itself, and ``audit_mirror`` exists to catch a missed one (its per-field
loop now compares ``_containing_set``; the watcher slots have their own
audits). An owned container reads an immutable fresh value, so an
in-place edit raises instead of being lost (Stage 7b spec §5.4).
A subclass that HIDES a mirrored attribute behind its own property is caught
per class at registration (``_hidden_fields``): Torpedo (its
``_containing_set`` and ``_radius`` are properties) is the one class that
gets no row, by design, and any other class hiding a mirrored field raises
TypeError there (Stage 3e spec §3). A torpedo's fields live instead in its
row of the torpedo TABLE, kept in ``projectiles._active`` order (the K3
section below: the ``_OwnedTorp`` kinds, ``torpedo_row_add``).

Rows live exactly as long as their Python object: ``register`` in
``__init__`` puts the row's ``RowToken`` in the object's ``__dict__``
(``ROW_TOKEN``; Stage 7e). The token is native and untracked by the
collector; when the ``__dict__`` dies its dealloc records the free in a
native list, running no Python, and the next drain point frees it
(``drain``: no row is freed while a kernel computes). A row's handle finds
its object again through ONE native table for every kind (``row_object`` /
``row_objects``; one weak reference a row, no callback), which replaced
``_registry`` (Stage 7e Task 3). One tracked object a row beyond the
object (``tests/unit/test_native_row_cost_census.py``).
HAZARDS (nothing in the engine does any of them): rebinding an object's
``__dict__`` or deleting its ``ROW_TOKEN`` entry frees the row there, and a
pickle round trip of an AI node or condition makes its own token
(``tests/unit/test_native_row_tokens.py``); ``copy.copy`` of any other row
object SHARES the one token, so the row lives until BOTH die; the hazard
is that the row object table names only the original, so once it dies a
handle lookup returns None while the copy lives. ``copy.deepcopy`` of one
raises TypeError (a token cannot be copied). Unguarded by a test.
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
  ``DAUNTLESS_NATIVE_AUDIT=1`` audits the mirror fields that still have a
  Python copy; it stands no kernel down.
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
_audit = False
_failures: list = []
# Dispatched queries (sensor_detection, sensor_occlusion) the kernel answered,
# and the ones that fell back to the Python on its ValueError (a row-less
# object: the `_py_*` rules answer it).
_counts = {"native_calls": 0, "fallbacks": 0}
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
# row-tokens-design.md §2.2; our design): handle -> object for every row
# kind is ONE native table (native/src/host/combat_write_apply.h), one weak
# reference a row with no callback, made at registration beside the row's
# token (_register_row). It replaced `_registry` (a WeakValueDictionary: a
# KeyedRef a row) and aitree's own row table (AI rows' second weakref). Read
# through row_object(h) / row_objects() here, `_h.combat_row_object` on a
# hot path, its C++ inline natively. A freed row's entry is emptied by the
# drain's combat_unregister; forget_rows empties the table.
# The `__dict__` key of a row's RowToken (_dauntless_host.RowToken; Stage
# 7e Task 2, spec 2026-11-18-native-app-stage7e-row-tokens-design.md §2.1):
# the row handle and, for an ObjectClass, its transform slot. Its dealloc
# records the free (no Python) for drain(). So a row lives exactly as long
# as its object's __dict__ holds this entry: rebinding the __dict__ or
# deleting the entry frees the row there (nothing in the engine does
# either; tests/unit/test_native_row_tokens.py). `_nslot` stays the int
# every reader uses.
ROW_TOKEN = "_nrow"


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
_class_fields: dict = {}
_class_owned: dict = {}
_class_hidden: dict = {}

#: NativeField type for a flag the reader tests with ``is True`` (identity,
#: not truthiness): engine.appc.subsystems._is_offline on _radiation_out.
IS_TRUE = "is True"
#: NativeField type for an aim offset (`_target_offset`, `_held_offset`):
#: every Python reader tests `isinstance(offset, TGPoint3)`, so anything
#: else -- None, a plain tuple -- pushes "unset", exactly as it reads; a
#: TGPoint3 whose components float() refuses raises TypeError at the setter.
OFFSET = "offset"
#: NativeField type for an int-or-None (``TorpedoSystem._selected_slot``):
#: None pushes -1 (slots are never negative).
OPT_INT = "opt int"


class _NoInit:
    def __repr__(self) -> str:
        return "NO_INIT"


#: An owned field's `init=` when the old `__init__` chain never assigned it
#: (Stage 9+10 Task A3, spec §4.2 A3): the row plan leaves it unset, so it
#: reads what an unset field reads (AttributeError, or a kind's default).
NO_INIT = _NoInit()
#: A row plan template op's code (ai_row_init.cc's OpCode, in order): an int
#: field, a float field, a ref field, an Ids field, a container node's child
#: list (a rebind: a fresh version), the AI node's ship ref (the init call's
#: argument; the value names its keep).
INIT_I, INIT_F, INIT_REF, INIT_IDS, INIT_CHILDREN, INIT_SHIP = range(6)

# system name -> (the map's Profile object, its Profile row handle). One row
# per system map, registered lazily at the first frame push that needs it.
_profiles: dict = {}
# system name -> the sets whose row was last pushed naming that system's
# Profile row (weakly held): the ones re-pushed when the row is replaced.
_profile_sets: dict = {}

_KIND_SHIFT = 60
_INT64_LIMIT = 1 << 63

# The one-call scalar push (combat_push_scalar, spec 2026-11-02 §4.2): a
# NativeField type -> its push code's name in combat_push_codes(). Every
# other type keeps NativeField._push.
_PUSH_CODE_NAMES = {float: "PUSH_FLOAT", int: "PUSH_INT", bool: "PUSH_BOOL",
                    IS_TRUE: "PUSH_IS_TRUE", OPT_INT: "PUSH_OPT_INT"}

# Setter validation (Stage 3e, spec 2026-11-14 §2.1; our design): the value
# types a NativeField of each type accepts with no check, because its row
# encodes every value of them. A type absent here is checked by the field's
# _validate; a type in _TOTAL_TYPES encodes every value (IS_TRUE tests
# `is True`), so it is never checked. OFFSET maps a value of the wrong
# shape to unset but is checked all the same (final fix wave): a TGPoint3
# whose component float() refuses raises at the setter, before anything is
# written.
_TRUSTED = {float: (float, bool), bool: (bool, int, float, type(None))}
_TOTAL_TYPES = (IS_TRUE,)
_push_codes: dict = {}


# ── Required bindings and push codes ─────────────────────────────────────────

#: Every binding a current build has; one missing means the .so is older
#: than this module (a stale build: configure raises, naming it).
_REQUIRED_BINDINGS = (
    "combat_register", "combat_row_token", "combat_push_scalar", "combat_set_applier",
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
    # The pose state owned by the row (Stage 3c Task 13; OwnedPoseMap).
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
    # One init call per AI / condition row, from its type's row plan
    # (Stage 9+10 Task A3, spec §4.2 A3; ai_row_init.cc).
    "ai_node_init", "condition_init", "ai_row_plans_clear",
    # The AI node and condition id lookups (Stage 9+10 Task B6, ai_ids.h).
    "ai_ids_install", "ai_id_init", "condition_script_id_bind", "ai_ids_bind_deferred",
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
    """Make the mirror live (_go_live) and read the audit from `environ`
    (module docstring). Raises RuntimeError when the bindings are missing or
    stale (naming every missing one) or the self-check fails (naming what
    differed): no kernel has another copy to fall back to (M2, M10). The
    audit does not excuse it.

    Every call pushes the mirror's own state again (the globals, which carry
    the player and the articulation override, every rig and the part
    generation): a test's combat_clear empties them, and a repeat push of
    what the mirror holds changes nothing (Stage 7a §2.3; our design)."""
    global _audit
    audit = environ.get("DAUNTLESS_NATIVE_AUDIT") == "1"
    # The audit is on only once every row is pushed: auditing rows that
    # were never pushed would record every field of every row, every tick.
    _audit = False
    _go_live()
    _audit = audit


def _go_live() -> None:
    """The mirror live: every binding present, the self-check passed, every
    object registered before it given its row (_register_pending), and the
    mirror's own state pushed. Raises RuntimeError otherwise (configure's
    message), changing nothing. Leaves the audit alone: configure()'s.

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
    _pending_id_binds.clear()


def _push_mirror_state() -> None:
    """The mirror's own state, which a test's combat_clear empties: the
    globals (the player and the articulation override with them), every
    rig and the part generation."""
    push_globals()
    push_all_rigs()
    _h.combat_set_part_gen(_part_gen)


def _take_back_rows(handles) -> None:
    """A failed go-live's rows, undone as forget_rows undoes a row: the
    owned values handed back (the dict's, where it still has them, win),
    the handle forgotten everywhere Python and the set index hold it, and
    the row freed at the next drain, here (the object's row token lets go
    of the handle, keeping an Object's transform slot, so the object's
    death does not free it again). Objects still pending stay pending."""
    for h in handles:
        obj = _h.combat_row_object(h)
        if obj is None:
            continue
        d = obj.__dict__
        tok = d.get(ROW_TOKEN)
        if tok is not None and tok.handle == h:
            tok.handle = -1
        if d.get("_nslot") == h:
            hand_back_owned(obj)
            d.pop("_nslot", None)
            d.pop("_native_pieces_state", None)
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


def audit_enabled() -> bool:
    return _audit


def _unconfigure() -> None:
    """Tests only: back to the state before the first configure(), so a test
    can reach configure()'s failure paths and the deferred registration
    (Stage 7a §2.3). Every row is forgotten first (forget_rows, then the
    mirror cleared): an object has a row only while the mirror is live."""
    global _enabled, _audit
    forget_rows()
    if available():
        _h.combat_clear()
    _enabled = False
    _audit = False


def reset() -> None:
    """Counts, caches and open kernel sessions cleared, for a test (nothing
    in the engine calls it). The mirror stays live and every row with it
    (Stage 7a §2.3): only `_unconfigure` (tests) goes back before
    configure()."""
    global _audit
    if hasattr(_h, "aitree_roster_no_row"):
        from engine.appc import ai_driver
        ai_driver.reset_roster_refusals()
    _audit = False
    for k in _k1_no_fire_py:
        _k1_no_fire_py[k] = 0
    _failures.clear()
    _logged_once.clear()
    _owned_ref_counts["ref_list_mismatch"] = 0
    _owned_arm_failures["arm_refused"] = 0
    _ai_row_counts["last_status_coerced"] = 0
    _setter_refusals.clear()
    # The part-map generation is NOT reset: it is monotonic for the process,
    # so a slot stamped before the reset can never read fresh again.
    _forget_part_caches()
    # Per-class caches: a class patched or re-based since must recompute.
    _kind_by_type.clear()
    # The field caches too: each keys its class strongly, so a class a test
    # defined would otherwise outlive the test (and every later
    # __subclasses__() walk would see it).
    _class_fields.clear()
    _class_owned.clear()
    _class_hidden.clear()
    _repair_bay_by_type.clear()
    _power_kind_by_type.clear()
    _nebula_stock_by_type.clear()
    _warp_stock_by_type.clear()
    _defensive_stock_by_type.clear()
    _warp_in_by_type.clear()
    _warp_hold_by_type.clear()
    _ain_isa_by_type.clear()
    clear_row_plans()
    _dmg_classes.clear()
    for k in _dmg_counts:
        _dmg_counts[k] = 0
    for k in _dmg_python:
        _dmg_python[k] = 0
    for k in _dmg_refusals:
        _dmg_refusals[k] = 0
    _dmg_ctx[0] = None
    global _pulse_stale
    _pulse_stale = False
    _counts["native_calls"] = 0
    _counts["fallbacks"] = 0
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
        _h.combat_push_reset_counts()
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

    "fast_pushes": scalar NativeField pushes stored by
    combat_push_scalar. "owned_refs" ({"ref_list_mismatch": n}): owned ref
    list reads whose unnamed entries did not match their side list
    (OwnedRefList; each logged once).

    K0 (`sim.weapons`, the charging kernel): the kernel's "k0_steps"
    (weapons stepped natively), "k0_records" ({DONE, DEPLETE_STOP,
    RELOADED, WATCH, HOLD_STOP: n}; only DONE is returned), "k0_refusals"
    (what K0 refused by K0Reason name, k0_charging.h REFUSALS: no_row,
    not_weapon_system, stale_row, slot_heal, power_level, parent,
    unrepresentable, unknown_kind, watcher -- a pulse cannon whose charge
    watcher it does not own; zeros included; that weapon or ship was not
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
    _probe_walk, _audit, _sets, _kind, _gate_row: the rows could not answer
    every gate, so the old body called them by name), the K1 session's
    target-list read made in Python (session_target_list), TargetVisible's
    and subsystems_hidden's (target_visible_python, hidden_*). In stock play
    each should stay 0: one taken is a bug to fix, not a path to keep."""
    c = dict(_counts)
    c.update(_k2_steps)
    c["owned_refs"] = owned_ref_counts()
    if available():
        c.update(_h.combat_k0_counts())
        c.update(_h.combat_push_counts())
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
    d = getattr(value, "__dict__", None)
    if d is None:
        return None
    return d.get("_nslot")


def _repush_field(obj, name: str) -> None:
    h = obj.__dict__.get("_nslot")
    if h is None or name not in obj.__dict__:
        return
    for attr, field in _fields_of(type(obj)):
        if attr == name:
            field._push(obj, h, obj.__dict__[name])
            return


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
# ruling): field name -> count since the last reset(). Stock reads 0.
_setter_refusals: dict = {}


def setter_refusals() -> dict:
    """{field name: refusals} since the last reset(): each a value a
    setter raised TypeError for because the row cannot hold it
    (`_cannot_hold`; spec 2026-11-18 §5.2). A fresh dict; stock reads
    empty."""
    return dict(_setter_refusals)


def _cannot_hold(field, value, e, count: bool = True) -> TypeError:
    """The TypeError a mirrored setter raises for a value its row cannot
    hold (Stage 3e; our design): nothing has been written. Counted in
    setter_refusals() under the field's name (Stage 7b) -- unless `count`
    is false: a PUSH that meets a value no setter checked (a registration's
    or a re-push's value that reached the dict without its setter: an
    in-place edit before push_field) raises the same error, but no setter
    refused anything, so it is not a setter refusal."""
    name = getattr(field, "_name", "?")
    if count:
        _setter_refusals[name] = _setter_refusals.get(name, 0) + 1
    return TypeError("%s cannot hold %r: %s"
                     % (name, type(value).__name__, e))


def _int64(v) -> None:
    """OverflowError for an int the int64 row cannot hold."""
    if not -_INT64_LIMIT <= v < _INT64_LIMIT:
        raise OverflowError("%d does not fit the int64 row" % v)


# ── Descriptors ──────────────────────────────────────────────────────────────

class NativeField:
    """A mirrored attribute. ``type_``: float, int, bool (truthiness),
    IS_TRUE (``is True``), list (ordered ids) or set (unordered ids). ``key``
    names the mirror field when it differs from the attribute (the subsystem
    radius is "Subsystem._radius"). No __get__: reads stay plain
    instance-dict reads.

    A scalar type (float, int, bool, IS_TRUE, OPT_INT) pushes in ONE call,
    combat_push_scalar, which encodes in C++ by _encode's rules
    (`_push_scalar`); _encode / _push stay the reference, and a subclass
    with its own _encode or _push keeps _push.

    A write is VALIDATED (Stage 3e, spec 2026-11-14 §2.1; our design): a
    value the row cannot hold raises TypeError at the assignment, with or
    without a row, before anything is written (before 3e it dropped the
    object's row). What a field accepts is exactly what its encoding takes
    (`_validate`): float() for float, int() within int64 for int and
    OPT_INT (None too), a truth value for bool, an iterable of int()s
    within int64 for list and set; OFFSET every value but a TGPoint3 whose
    components float() refuses (any other value is unset); IS_TRUE, and a
    subclass whose encoding is total (`_total`), take every value. The value
    is stored as given."""

    #: The field's encoding takes every value: its writes are never checked.
    _total = False

    def __init__(self, type_=float, key=None) -> None:
        self._type = type_
        self._key = key
        self._trusted = (None if self._total or type_ in _TOTAL_TYPES
                         else _TRUSTED.get(type_, ()))

    def __set_name__(self, owner, name) -> None:
        self._name = name
        if self._key is None:
            self._key = name
        # The combat_dump key: the field's own name ("Subsystem._radius"
        # dumps as "_radius").
        self._dump_key = self._key.rsplit(".", 1)[-1]
        cls = type(self)
        own = (cls._encode is NativeField._encode
               and cls._push is NativeField._push)
        # The push code's name, or None: this field takes _push.
        self._scalar = _PUSH_CODE_NAMES.get(self._type) if own else None
        self._fast = None           # (field id, push code), at first push

    def __set__(self, obj, value) -> None:
        tr = self._trusted
        if tr is not None and type(value) not in tr:
            self._validate(value)
        obj.__dict__[self._name] = value
        h = obj.__dict__.get("_nslot")
        if h is not None:
            if _get_ident() != _MAIN_IDENT:
                _queue_push(obj, _repush_native, self, self._name)
            elif self._scalar is None:
                self._push(obj, h, value)
            else:
                self._push_scalar(obj, h, value)

    def _validate(self, value):
        """`value` if the row can hold it (by _encode's rules, int64 range
        included), else TypeError."""
        try:
            v = self._encode(value)
            t = self._type
            if t is int or t is OPT_INT:
                _int64(v)
            elif (t is list or t is set) \
                    and type(self)._encode is NativeField._encode:
                for i in v:
                    _int64(i)
        except (TypeError, ValueError, OverflowError, AttributeError) as e:
            raise _cannot_hold(self, value, e) from None
        return value

    def _push_scalar(self, obj, h, value) -> None:
        """_push for a scalar type in one binding call. It raises what the
        binding raises (Stage 3e; our design): ValueError for a stale
        handle, or for a value that reached the row without its setter and
        that the binding's float()/int() refuses; TypeError or
        OverflowError for other such values. The setter validates by
        _encode's rules, which the binding encodes by, so a value written
        through it raises only for a stale handle. Nothing is dropped."""
        fast = self._fast
        if fast is None:
            fast = self._fast = (_fid(self._key), _push_code(self._scalar))
        _h.combat_push_scalar(h, fast[0], fast[1], value)

    def _encode(self, value):
        t = self._type
        if t is float:
            return float(value)
        if t is bool:
            return 1 if value else 0
        if t is IS_TRUE:
            return 1 if value is True else 0
        if t is int:
            return int(value)
        if t is OPT_INT:
            return -1 if value is None else int(value)
        if t is OFFSET:
            if isinstance(value, TGPoint3):
                return [float(value.x), float(value.y), float(value.z)]
            return []
        return [int(i) for i in value]

    def _push(self, obj, h, value) -> None:
        try:
            v = self._encode(value)
        except (TypeError, ValueError, OverflowError, AttributeError) as e:
            # The setter validated it: a value that reached the dict without
            # it (an in-place edit before push_field) raises, never drops.
            raise _cannot_hold(self, value, e, count=False) from None
        t = self._type
        if t is float:
            fn = _h.combat_set_f
        elif t is list or t is set:
            fn = _h.combat_set_ids
        elif t is OFFSET:
            fn = _h.combat_set_fv
        else:
            fn = _h.combat_set_i
        _call(obj, fn, h, _fid(self._key), v)

    def _matches(self, value, mirrored) -> bool:
        try:
            v = self._encode(value)
        except (TypeError, ValueError, OverflowError):
            return False
        if self._type is float:
            return v.hex() == float(mirrored).hex()
        if self._type is set:
            return sorted(set(v)) == mirrored
        if self._type is OFFSET:
            if mirrored is None:
                return v == []
            return _hexes(v) == _hexes(mirrored)
        return v == mirrored


def _hexes(values) -> tuple:
    return tuple(float(x).hex() for x in values)



#: An armed scalar's Python type in the C read (OwnedDescr's `_c_sub`), by
#: its push code's name: what combat_get_scalar returns for that code.
_C_SCALARS = {"PUSH_FLOAT": 0, "PUSH_INT": 1, "PUSH_OPT_INT": 1,
              "PUSH_BOOL": 2, "PUSH_IS_TRUE": 2}
#: OwnedDescr's armed kinds (owned_descr.cc): never (every read is the slow
#: body's), a scalar, a point, a ref; and the torpedo table's (Stage 7b Task 5
#: review M1: `_k3_row`, a TorpField id) float, point and ref.
_C_NEVER, _C_SCALAR, _C_POINT, _C_REF = -1, 1, 2, 3

# `_c_arm` refusals (a wrong extra-argument count or a field id out of range
# on a mismatched build): the descriptor is armed "never" (the Python read,
# slower, exact) instead of raising on every read (7b final review N5).
_owned_arm_failures = {"arm_refused": 0}


def owned_arm_failures() -> dict:
    """{"arm_refused": n}: owned descriptors whose `_c_arm` was refused and
    that read in Python instead (each logged once)."""
    return dict(_owned_arm_failures)


def _arm_checked(descr, kind, fid, sub, *extra) -> None:
    try:
        descr._c_arm(kind, fid, sub, *extra)
    except ValueError as e:
        _owned_arm_failures["arm_refused"] += 1
        _log_once(("arm_refused", getattr(descr, "_name", None)),
                  "an owned field (%s) could not arm its C read (%s): it "
                  "reads in Python" % (getattr(descr, "_name", "?"), e))
        descr._c_arm(_C_NEVER, 0, 0)
_C_TORP_FLOAT, _C_TORP_POINT, _C_TORP_REF = 4, 5, 6
#: The aggregates' (Stage 7b Task 6b, the controller's ruling): the row
#: path builds the container in C (owned_descr.cc aggregate_read).
_C_FLOATS, _C_IDS, _C_VEC, _C_REFLIST, _C_SLOTMAP = 7, 8, 9, 10, 11
_C_SPHERES, _C_HULLBOX, _C_RAMP = 12, 13, 14


class OwnedField(NativeField, _h.OwnedDescr):
    """A scalar the C++ mirror row OWNS (native App layer Stage 3a; our
    design). While the object has a row, the row is
    the only copy: a read is combat_get_scalar, a write pushes and stores
    nothing in __dict__, so a value C++ writes (the native subsystem stage)
    is what Python sees. With no row it is a plain __dict__ attribute
    (AttributeError if never set). An object has a row only while the
    mirror is live (Stage 7a D1). `register` moves a value set earlier into
    the row; `hand_back_owned` (forget_rows) moves it back out before the rows
    are cleared. Off the main thread a write is queued with its value (a
    main-thread read sees it after the next drain). A write is validated
    first, as NativeField's (Stage 3e): a value the row cannot hold raises
    TypeError and changes nothing. Every engine declaration is
    the stricter OwnedScalar (Stage 3e): this base is the descriptor
    machinery its kin share.

    THE READ IS C (Stage 7b Task 1, spec 2026-11-18 §3.1 option A, the
    controller's Q5 ruling, §3.2 Outcome; our design): the second base,
    `_dauntless_host.OwnedDescr`, has a C tp_descr_get that answers the ROW
    path of a scalar (this class), a point (OwnedPoint) or a ref (OwnedRef)
    with the same mirror read the Python body makes, and calls `_get_slow`
    -- that body, the `__get__` before 7b and the reference every C replica
    is checked against -- for every other case (owned_descr.cc). Task 6b
    extended the C read to the torpedo table's fields and the aggregates
    (float list, ids, vec, ref list, slot map, spheres, hull box, ramp:
    kinds 4-14, each class setting `__get__ = _h.OwnedDescr.__get__`). Which
    kind a descriptor is read as is decided once, by `_arm` at its first
    instance read: only a class whose read is exactly the replicated body
    is armed (`_c_shape`), any other "never". A subclass with a Python
    `__get__` of its own keeps it (the C slot is then never called):
    OwnedOptView, AngularSpaceField, the memos."""

    #: The value the old constructor chain assigned (Stage 9+10 Task A3;
    #: row_plan), or NO_INIT. A kind that takes `init=` sets it and has an
    #: `_init_ops(value)`: the template ops and dict keeps a fresh row gets.
    _init = NO_INIT

    def _get_slow(self, obj, owner=None):
        """The read: the row, a stale handle's dict copy, the dict, or
        `_off_row`."""
        if obj is None:
            return self
        if _owned_pending and "_nslot" in obj.__dict__ \
                and _get_ident() != _MAIN_IDENT:
            obj = _queued_view(self, obj)     # read-your-writes (§5.4)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            fast = self._fast
            if fast is None:
                fast = self._fast = (
                    _fid(self._key), _push_code(self._scalar))
            try:
                return _h.combat_get_scalar(h, fast[0], fast[1])
            except ValueError:
                pass            # a stale handle: the dict copy, if any
        try:
            return d[self._name]
        except KeyError:
            return self._off_row(d)

    def _c_shape(self) -> tuple:
        """(kind, sub) the C read serves this descriptor as: a scalar when
        its class reads with exactly OwnedField's body (`_get_slow`,
        `_read`), else never."""
        cls = type(self)
        if cls._get_slow is OwnedField._get_slow \
                and cls._read is OwnedField._read:
            sub = _C_SCALARS.get(getattr(self, "_scalar", None))
            if sub is not None:
                return _C_SCALAR, sub
        return _C_NEVER, 0

    def _arm(self) -> None:
        """Arm the C read (OwnedDescr._c_arm), once, at the first instance
        read (owned_descr.cc calls it): the kind `_c_shape` names and the
        field id, or never for a key the build has no field for (the slow
        body then raises where it always did)."""
        kind, sub = self._c_shape()
        fid, extra = 0, ()
        if kind != _C_NEVER:
            try:
                fid = _fid(self._key)
                extra = self._c_extra()
            except (KeyError, AttributeError):
                kind, sub, fid, extra = _C_NEVER, 0, 0, ()
        _arm_checked(self, kind, fid, sub, *extra)

    def _c_extra(self) -> tuple:
        """The armed kind's extra `_c_arm` arguments: a ref list's side and
        keep keys, the slot map's side key, the hull box's and the ramp's
        other field ids. None by default."""
        return ()

    def __set__(self, obj, value) -> None:
        tr = self._trusted
        if tr is not None and type(value) not in tr:
            self._validate(value)
        self._store(obj, value)

    def _store(self, obj, value) -> None:
        """A validated value into the row, the queue, or (no row) the
        dict."""
        d = obj.__dict__
        h = d.get("_nslot")
        if h is None:
            d[self._name] = value
        elif _get_ident() != _MAIN_IDENT:
            _queue_owned(obj, _push_owned_queued, (self, value), self._name)
        else:
            self._set_row(obj, h, value)

    def _set_row(self, obj, h, value) -> None:
        """A SETTER's write of a validated value into row `h`, on the main
        thread (at the assignment, or at the drain for one queued off it):
        the push, and any side effect a kind attaches to an assignment
        (Stage 7b: OwnedMountRef's mount order and arriving flag), so a
        queued write carries its side effect in the same item.
        Registration's push (`_push`) makes none."""
        self._push_scalar(obj, h, value)

    def _store_rowless(self, obj, value) -> None:
        """A queued write applied to an object with no row (the drain item's
        row-less branch, and the read-your-writes shadow's replay): the
        plain dict store, plus any side effect the kind's own row-less
        assignment makes (OwnedMaxReady's resize; Stage 7b Task 4 review
        L2)."""
        obj.__dict__[self._name] = value

    def _off_row(self, d):
        """A read neither the row nor the dict can answer (no row, or a
        stale one, and never set): AttributeError, as a missing attribute.
        An object has a row only once it is pushed (Stage 7a D1), so there
        is no other copy to read."""
        raise AttributeError(self._name) from None

    def _read(self, h):
        """The field's value as the row holds it (ValueError: stale)."""
        fast = self._fast
        if fast is None:
            fast = self._fast = (_fid(self._key), _push_code(self._scalar))
        return _h.combat_get_scalar(h, fast[0], fast[1])

    def _hand_back(self, obj, h) -> None:
        """hand_back_owned for this field: the row's value into __dict__. A
        name already in the dict stays (none is while the row lives:
        registration moved it in, _release). ValueError: a stale handle."""
        d = obj.__dict__
        if self._name not in d:
            d[self._name] = self._read(h)

    def _release(self, obj, h) -> None:
        """Registration pushed the value: the row owns it now."""
        obj.__dict__.pop(self._name, None)


def _integral(value) -> int:
    """`value` as the int64 an int row holds: an int, a bool (its int
    value) or an integral float; TypeError for anything else (NaN, an
    infinity, a fraction), OverflowError past int64."""
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")) \
                or value != int(value):
            raise TypeError("not integral: %r" % value)
    elif not isinstance(value, int):
        raise TypeError("not an int: %r" % type(value).__name__)
    v = int(value)
    if not -_INT64_LIMIT <= v < _INT64_LIMIT:
        raise OverflowError("does not fit the int64 row")
    return v


class OwnedScalar(OwnedField):
    """An OwnedField whose write is VALIDATED (native App layer Stage 3c,
    spec sections 4.1 and 8.2; our design): the motion scalars
    `_current_speed` and `_turn_goal_owns_setpoint` and the AI due stamp;
    since Stage 3e every owned scalar (the 3a/3b power, shield, cloak and
    weapon state too). A value the row cannot hold raises TypeError at the
    assignment, with or without a row, and changes nothing, as OwnedPoint
    and OwnedOptTuple do (before 3e the 3a/3b OwnedField dropped the
    object's row instead, which would stop the ship). Four kinds, each what
    it accepts and what it stores (with no row the value as stored sits in
    __dict__; with one, the row's encoding, _encode):
      float    what float() takes but a string (a number, never a numeric
               string, as OwnedPoint); stored as given, the row a double;
      bool     what has a truth value; stored as given, the row 0 / 1;
      int      an int, a bool or an integral float within int64 (Stage 3d;
               NaN, an infinity, a fraction or an out-of-range value
               raises); stored as int(value), the row an int64;
      IS_TRUE  a flag its readers test with `is True` (_radiation_out):
               what has a truth value; stored as given, the row
               `value is True` (so 1 reads not out)."""

    def __init__(self, type_=float, key=None, init=NO_INIT) -> None:
        if type_ not in (float, bool, int, IS_TRUE):
            raise TypeError("OwnedScalar is float, bool, int or IS_TRUE")
        super().__init__(type_, key)
        if init is not NO_INIT:
            self._validate(init)
        self._init = init

    def _init_ops(self, value) -> tuple:
        """Row plan (Stage 9+10 Task A3): what `__set__` of `value` writes
        into a fresh row, as template ops (the push's own encoding)."""
        if self._type is int:
            value = int(value)
        code = INIT_F if self._type is float else INIT_I
        return ((code, _fid(self._key), self._encode(value)),), ()

    def _validate(self, value) -> None:
        try:
            if self._type is bool or self._type is IS_TRUE:
                bool(value)
                return
            if self._type is int:
                # An int, a bool (its int value) or an integral float; the
                # row is an int64 (Stage 3d: the int kind for the condition
                # state fields; our design).
                _integral(value)
                return
            if isinstance(value, (str, bytes)):
                raise TypeError("not a number: %r" % type(value).__name__)
            float(value)
        except (TypeError, ValueError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None

    def __set__(self, obj, value) -> None:
        t = type(value)
        # A bool is valid for every kind, a float for all but int.
        if t is not bool and (t is not float or self._type is int):
            self._validate(value)
        if self._type is int:
            value = int(value)
        self._store(obj, value)


class OwnedOptInt(OwnedScalar):
    """An int or None the row OWNS (TorpedoSystem._selected_slot; Stage 7b
    Task 4, our design): the row's int64 holds None as -1 (PUSH_OPT_INT, as
    the mirrored OPT_INT pushed it), and reads it back as None. So -1 itself
    is the one int the row cannot hold apart from None: refused, counted
    (spec §5.2), as every other value OwnedScalar's int kind refuses (a
    fraction, NaN, a string). An integral float is stored as its int. The
    read is the Python body (the C get serves no None)."""

    def __init__(self, key=None) -> None:
        OwnedField.__init__(self, OPT_INT, key)

    def _validate(self, value) -> None:
        if value is None:
            return
        try:
            if _integral(value) == -1:
                raise ValueError("-1 is the row's None")
        except (TypeError, ValueError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None

    def __set__(self, obj, value) -> None:
        if value is not None:
            self._validate(value)
            value = int(value)
        self._store(obj, value)

    def _get_slow(self, obj, owner=None):
        v = OwnedField._get_slow(self, obj, owner)
        return None if type(v) is int and v == -1 else v

    # A Python read: the C base's scalar read would hand out the -1.
    __get__ = _get_slow

    def _c_shape(self) -> tuple:
        return _C_NEVER, 0

    def _read(self, h):
        v = OwnedField._read(self, h)
        return None if v == -1 else v


#: The AI node table's counts (native App layer Stage 5c): how many
#: `_last_preprocess_status` writes PreprocessStatusField coerced.
_ai_row_counts = {"last_status_coerced": 0}


def ai_row_counts() -> dict:
    """The AI node table's counts (Stage 5c Task 2): `last_status_coerced`,
    the `_last_preprocess_status` writes that stored a value other than the
    one given (PreprocessStatusField, plan P17). A fresh dict."""
    return dict(_ai_row_counts)


class PreprocessStatusField(OwnedScalar):
    """PreprocessingAI._last_preprocess_status, owned by the node's AiNode
    row (native App layer Stage 5c Task 2; spec R9, plan P17, pre-flight
    PF8; our design). The oracle stores the preprocessor's raw result, which
    the int64 row cannot always hold, so the write maps it: an exact int
    (`int`, not `bool`) that is one of PS_NORMAL..PS_INVALID (0-4) is stored
    as given; any other value (an int outside 0-4 such as 7 or 2**70, a
    bool, a float, a string, None) is mapped by R9 LITERALLY, the walk's
    live arm's order (aitree.cc map_ps, the oracle's three tests): 1 if it
    `== PS_SKIP_ACTIVE`, elif 2 if `== PS_SKIP_DORMANT`, elif 0 if
    `not (value != PS_NORMAL)`, elif 3 if `== PS_DONE`, else PS_INVALID;
    counted (`ai_row_counts()["last_status_coerced"]`) and logged once. A
    comparison (or its truth test) that raises raises here, as the live
    arm's comparison raised, and nothing is stored or counted. The walk's
    decision is unchanged, and both walkers write through this descriptor,
    so they store the same int. (For an exact int 0-4 the order gives the
    value itself, which is why it, and aitree.cc owned_set's row write, store
    it as given.)"""

    #: PreprocessingAI.PS_NORMAL..PS_INVALID, in order (engine/appc/ai.py;
    #: pinned by tests/unit/test_ai_node_owned_fields.py).
    _PS = (0, 1, 2, 3, 4)

    def __init__(self, key=None, init=NO_INIT) -> None:
        if init is not NO_INIT and (type(init) is not int
                                    or not 0 <= init <= 4):
            raise TypeError("a PreprocessStatusField init is an exact int "
                            "0-4 (stored as given)")
        super().__init__(int, key, init)

    def _validate(self, value) -> None:
        return None                 # every value maps (__set__)

    def __set__(self, obj, value) -> None:
        if type(value) is not int or not 0 <= value <= 4:
            value = self._coerce(value)
        self._store(obj, value)

    def _coerce(self, value) -> int:
        normal, skip_active, skip_dormant, done, invalid = self._PS
        if value == skip_active:
            stored = skip_active
        elif value == skip_dormant:
            stored = skip_dormant
        elif not (value != normal):
            stored = normal
        elif value == done:
            stored = done
        else:
            stored = invalid
        _ai_row_counts["last_status_coerced"] += 1
        _log_once(("last_status_coerced", self._name),
                  lambda: "%s: a value the row cannot hold as given (%s) "
                          "is stored as %d (ai_row_counts "
                          "last_status_coerced)"
                          % (self._name, type(value).__name__, stored))
        return stored


def _push_owned_queued(obj, arg) -> None:
    field, value = arg
    h = obj.__dict__.get("_nslot")
    if h is not None:
        field._set_row(obj, h, value)
    else:
        field._store_rowless(obj, value)


def _owned_fields_of(cls) -> tuple:
    """(attribute name, OwnedField) for every owned field of cls. Computed
    once per class, cleared with _fields_of's cache."""
    owned = _class_owned.get(cls)
    if owned is None:
        owned = _class_owned[cls] = tuple(
            (n, f) for n, f in _fields_of(cls) if isinstance(f, OwnedField))
    return owned


def hand_back_owned(obj) -> None:
    """Read every owned field of `obj` from its row into its __dict__, for a
    row about to be freed or forgotten. A name already in the dict stays.
    The watchers the object adopted hand their `_value` back too."""
    d = obj.__dict__
    h = d.get("_nslot")
    if h is None:
        return
    for _name, field in _owned_fields_of(type(obj)):
        try:
            field._hand_back(obj, h)
        except ValueError:
            pass            # a stale handle: nothing left to read
    _hand_back_watchers(obj, h)


class _OwnedAggregate(OwnedField):
    """An OwnedField that is a list or set (native App layer Stage 3a; our
    design): the row is the only copy while it lives; with no row it is a
    plain __dict__ attribute. A subclass supplies
    `_validate(value)` (Stage 3e: the value to store, or TypeError for one
    the row cannot hold, raised at the assignment with or without a row,
    before anything is written; the default takes every value), `_read(h)`
    (the value as the row holds it), `_write(obj, h, value)` and
    `_hand_back`. A read is a fresh immutable value (a tuple, a frozenset),
    so an in-place write raises rather than being lost."""

    def _get_slow(self, obj, owner=None):
        if obj is None:
            return self
        if _owned_pending and "_nslot" in obj.__dict__ \
                and _get_ident() != _MAIN_IDENT:
            obj = _queued_view(self, obj)     # read-your-writes (§5.4)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            try:
                return self._read_view(h)
            except ValueError:
                pass            # a stale handle: the dict copy, if any
        try:
            return d[self._name]
        except KeyError:
            return self._off_row(d)

    # The Python read. The kinds the C base serves take its read back
    # (`__get__ = _h.OwnedDescr.__get__` with a `_c_shape` of their own):
    # OwnedPoint and OwnedRef (Stage 7b Task 1), and since Task 6b the
    # container kinds (OwnedFloatList, OwnedRampField, OwnedNotifiedSet,
    # OwnedRefList, OwnedOffset, OwnedOptTuple, OwnedVecTuple, OwnedIds,
    # OwnedSlotMap, OwnedHullBox, OwnedSpheres), whose row path builds the
    # container in C (owned_descr.cc aggregate_read). The memos, the root
    # list, the pose map, the engage state and OwnedOptView keep this one.
    __get__ = _get_slow

    def _c_shape(self) -> tuple:
        return _C_NEVER, 0

    def __set__(self, obj, value) -> None:
        self._store(obj, self._validate(value))

    def _validate(self, value):
        return value

    def _push(self, obj, h, value) -> None:
        # A validated value always encodes: a ValueError is a stale handle,
        # and raises (Stage 3e).
        self._write(obj, h, value)

    _push_scalar = _push

    def _read_view(self, h):
        return self._read(h)

    def audit(self, value, row) -> bool:
        return True     # the row is the only copy: nothing to compare


class OwnedFloatList(_OwnedAggregate):
    """An ordered list of floats the row owns (a shield generator's
    `_charge_per_second`, a tube's `_reload_timers`). Reads a tuple; a
    whole-value write pushes; `set_at` pushes one index. A write must be a
    list or tuple of ints and floats (not a str): anything else raises
    TypeError at the setter, with or without a row (Stage 3e); `set_at`
    takes what float() takes. A value set before the row existed moves into
    it at registration; forget_rows hands it back as a list.

    A whole-value write of another length resizes the row in the same call
    (combat_set_floats replaces the row's list), so a kernel reading the
    row never meets the old length. `resizable=True` also gives `resize`
    (our design): a tube's slot lists, whose length is its MaxReady (Stage
    3b spec §4.4: `slot_heal` must never fire). The shield faces are a
    fixed shape and have no `resize`."""

    # The C base's read (Stage 7b Task 6b): the row path in C, else
    # _get_slow.
    __get__ = _h.OwnedDescr.__get__

    def __init__(self, key=None, resizable: bool = False) -> None:
        super().__init__(list, key)
        self._resizable = resizable

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is _OwnedAggregate._get_slow \
                and cls._read_view is OwnedFloatList._read_view:
            return _C_FLOATS, 0
        return _C_NEVER, 0

    def resize(self, obj, n: int, fill) -> None:
        """`obj.<field>` to `n` entries, as ONE whole-value write: the first
        min(len, n) kept, any new ones `fill`. With a row the row is resized
        by that write; without one the plain list is replaced. TypeError for
        a list that is not resizable."""
        if not self._resizable:
            raise TypeError("%s is not a resizable list" % self._name)
        n = max(0, int(n))
        kept = list(self.__get__(obj))[:n]
        self.__set__(obj, kept + [fill] * (n - len(kept)))

    def _read(self, h):
        return list(_h.combat_get_floats(h, _fid(self._key)))

    def _read_view(self, h):
        return _h.combat_get_floats(h, _fid(self._key))

    @staticmethod
    def _floats(value) -> list:
        """The row's list for `value` (TypeError: not a list or tuple of
        ints and floats)."""
        if type(value) not in (list, tuple):
            raise TypeError("not a list: %r" % type(value).__name__)
        out = []
        for x in value:
            if isinstance(x, (str, bytes)) or not isinstance(x, (int, float)):
                raise TypeError("not a number: %r" % type(x).__name__)
            out.append(float(x))
        return out

    def _validate(self, value):
        try:
            self._floats(value)
        except TypeError as e:
            raise _cannot_hold(self, value, e) from None
        return value

    def _write(self, obj, h, value) -> None:
        _h.combat_set_floats(h, _fid(self._key), self._floats(value))

    def set_at(self, obj, index: int, value) -> None:
        """`obj.<field>[index] = value`, as one pushed element (IndexError
        past the end, as a list raises). `value` is what float() takes;
        anything else raises TypeError first, with or without a row."""
        try:
            f = float(value)
        except (TypeError, ValueError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            if _get_ident() != _MAIN_IDENT:
                _queue_owned(obj, _set_at_queued, (self, index, value),
                            self._name)
                return
            # A stale handle raises ValueError (Stage 3e).
            if index < 0:       # as a list accepts [-1]
                index += len(_h.combat_get_floats(h, _fid(self._key)))
            _h.combat_push_float_at(h, _fid(self._key), index, f)
            return
        lst = d[self._name]
        if type(lst) is not list:
            lst = d[self._name] = list(lst)
        # float(value), what the row holds: a numeric string stored raw
        # would make a later register's push raise half-way (final wave).
        lst[index] = f


def _set_at_queued(obj, arg) -> None:
    field, index, value = arg
    field.set_at(obj, index, value)


class OwnedRampField(_OwnedAggregate):
    """ShieldSubsystem._ramp_fraction, owned: a list of floats or None (no
    charge tick yet: ApplyDamage reads the face live), pushed as
    `_ramp_fraction` (0.0 for None) and `_ramp_set` (1.0 where a float).
    Reads a tuple (None kept), so an in-place edit raises; assign the whole
    value or use `set_at`. A write must be a list or tuple of ints, floats
    and Nones (not a str): anything else raises TypeError at the setter,
    with or without a row (Stage 3e); `set_at` takes None or what float()
    takes."""

    __get__ = _h.OwnedDescr.__get__     # the C base's read (Stage 7b 6b)

    def __init__(self, key=None) -> None:
        super().__init__(list, key)

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is _OwnedAggregate._get_slow \
                and cls._read_view is OwnedRampField._read_view \
                and cls._read is OwnedRampField._read \
                and self._key == "_ramp_fraction":
            return _C_RAMP, 0
        return _C_NEVER, 0

    def _c_extra(self) -> tuple:
        return (_fid("_ramp_set"),)

    def _read(self, h):
        vals = _h.combat_get_floats(h, _fid("_ramp_fraction"))
        sets = _h.combat_get_floats(h, _fid("_ramp_set"))
        return [v if st else None for v, st in zip(vals, sets)]

    def _read_view(self, h):
        return tuple(self._read(h))

    def set_at(self, obj, index: int, value) -> None:
        """`obj.<field>[index] = value` (a float, or None), as one pushed
        element in each of the two row lists (IndexError past the end). A
        value float() does not take raises TypeError first, with or without
        a row."""
        try:
            f = 0.0 if value is None else float(value)
        except (TypeError, ValueError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            if _get_ident() != _MAIN_IDENT:
                _queue_owned(obj, _set_at_queued, (self, index, value),
                            self._name)
                return
            # A stale handle raises ValueError (Stage 3e).
            if index < 0:
                index += len(_h.combat_get_floats(
                    h, _fid("_ramp_fraction")))
            _h.combat_push_float_at(h, _fid("_ramp_fraction"), index, f)
            _h.combat_push_float_at(
                h, _fid("_ramp_set"), index, 0.0 if value is None else 1.0)
            return
        lst = d[self._name]
        if type(lst) is not list:
            lst = d[self._name] = list(lst)
        # None or float(value), as the row holds it (OwnedFloatList.set_at).
        lst[index] = None if value is None else f

    @staticmethod
    def _encode(value):
        """(the `_ramp_fraction` list, the `_ramp_set` list) for `value`
        (TypeError: not a list or tuple of ints, floats and Nones)."""
        if type(value) not in (list, tuple):
            raise TypeError("not a list: %r" % type(value).__name__)
        vals, sets = [], []
        for x in value:
            if x is None:
                vals.append(0.0)
                sets.append(0.0)
                continue
            if isinstance(x, (str, bytes)) or not isinstance(x, (int, float)):
                raise TypeError("not a number: %r" % type(x).__name__)
            vals.append(float(x))
            sets.append(1.0)
        return vals, sets

    def _validate(self, value):
        try:
            self._encode(value)
        except TypeError as e:
            raise _cannot_hold(self, value, e) from None
        return value

    def _write(self, obj, h, value) -> None:
        vals, sets = self._encode(value)
        _h.combat_set_floats(h, _fid("_ramp_fraction"), vals)
        _h.combat_set_floats(h, _fid("_ramp_set"), sets)


def _notify_ids(value):
    """subsystems._notify_key keys as the sorted Subsystem handles among
    them: a key the mirror has no row for (the id() of a member without
    one) is not kept."""
    sub = _kind("Subsystem")
    return sorted({k for k in value
                   if type(k) is int and k >= 0
                   and (k >> _KIND_SHIFT) == sub})


class OwnedNotifiedSet(_OwnedAggregate):
    """RepairSubsystem._cannot_complete_notified, owned: reads a frozenset
    of Subsystem handles (`_notify_ids`' encoding: a key the mirror has
    no row for is not kept, so forget_rows hands back the handles only). A
    write must be iterable: anything else raises TypeError at the setter
    (Stage 3e)."""

    __get__ = _h.OwnedDescr.__get__     # the C base's read (Stage 7b 6b)

    def __init__(self, key=None) -> None:
        super().__init__(set, key)

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is _OwnedAggregate._get_slow \
                and cls._read_view is OwnedNotifiedSet._read_view:
            return _C_IDS, 1
        return _C_NEVER, 0

    def _validate(self, value):
        try:
            iter(value)
        except TypeError as e:
            raise _cannot_hold(self, value, e) from None
        return value

    def _read(self, h):
        return set(_h.combat_get_ids(h, _fid(self._key)))

    def _read_view(self, h):
        return frozenset(_h.combat_get_ids(h, _fid(self._key)))

    def _write(self, obj, h, value) -> None:
        _h.combat_set_ids(h, _fid(self._key),
                          _notify_ids(value))


# What owned ref lists could not match (OwnedRefList._members): a row
# whose -2 entries disagree in number with the side list kept for them.
_owned_ref_counts = {"ref_list_mismatch": 0}


def owned_ref_counts() -> dict:
    """{"ref_list_mismatch": n}: owned ref list reads whose -2 entries did
    not match the side list (each logged once per field)."""
    return dict(_owned_ref_counts)


class _OwnedRefKind(_OwnedAggregate):
    """What OwnedRef and OwnedRefList share: the referent kind, the cached
    field id and the KEEP key.

    Liveness (controller ruling, spec §3.3; SDK-forced, the design ours):
    before 3b a ref field's `__dict__` copy kept its referent alive, and
    the row object table is weak, so a handle alone would let a target
    nothing else holds be collected and GetTarget / GetNumTargets change on
    GC timing.
    So every descriptor write also stores what it was given, strongly, in
    the NON-owned key `<name>_keep`, replaced by the next write. It is
    never read for the value: reads always resolve from the row (and -2 by
    its own rule). Kernel-written refs are copies of referents Python
    wrote (Task 8 verifies), so they are kept alive by some field's keep.
    Liveness may exceed today's until the next Python write of that field
    (a kernel clear leaves the keep in place): bounded, and harmless."""

    def __init__(self, target: str, type_, key=None) -> None:
        super().__init__(type_, key)
        self._target = target

    def __set_name__(self, owner, name) -> None:
        super().__set_name__(owner, name)
        self._keep = name + "_keep"

    def _id(self) -> int:
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        return f


class OwnedRef(_OwnedRefKind):
    """A reference the row OWNS (native App layer Stage 3b, spec §3.2 and
    §3.3; our design): a weapon's `_target`, a system's `_held_target`.
    The row holds the referent's handle, -1 for None, or -2
    (REF_UNREPRESENTABLE) for a referent the mirror cannot name
    (unregistered, or another kind).

    Read: a handle -> its object (row_object); -1 -> None; -2 -> the
    object kept in `<name>_keep`. So a script-set target the mirror
    cannot name reads back as itself. Our design, not SDK-forced: SWIG has
    no WeaponSystem GetTarget / SetTarget (only ShipClass, Torpedo,
    OptimizedFireScript and StartFiringEvent have one), and its
    Weapon.GetTargetID (App.py:5794) has no SDK caller on a weapon. The
    engine's own readers (WeaponSystem.GetTarget, the fire paths aiming at
    `_target` / `_held_target`) need the object written, as from the
    plain attribute this field replaced. Write: pushes the handle and keeps no
    `__dict__[name]` copy; a referent with no handle pushes -2. The
    referent written is kept in `<name>_keep` (_OwnedRefKind: liveness),
    which is never read for the value except at a -2 entry (Stage 7b
    Task 1, spec 2026-11-18 §5.1: before it the -2 referent sat in
    `__dict__[name]`; so no owned name is a key of the dict while the row
    lives). forget_rows hands back the object. A stale handle reads the
    dict copy, if any (never the keep).

    `lazy=True` (`ShipSubsystem._property`, the old PartKeyRefField's
    rule): a TGModelProperty referent with no row is registered at the
    push (subsystem properties are shared templates with no `__init__`
    hook).

    `part_key=True` (`ShipSubsystem._property`: physical_parents.property_of
    reads it): every assignment bumps the part-map generation
    (bump_part_gen; the old PartKeyRefField's rule), as OwnedPoint's
    `part_key`.

    ⚠️ A C++ writer must not store -2 here: the keep would name an object
    the row does not. The startfire glue's `_held_target` store
    (host_bindings.cc owned::set_held_target) replicates `_write`."""

    def __init__(self, target: str, key=None, lazy: bool = False,
                 part_key: bool = False, init=NO_INIT) -> None:
        super().__init__(target, None, key)
        self._lazy = lazy
        self._part_key = part_key
        if init is not NO_INIT and init is not None:
            raise TypeError("an OwnedRef's init is None (a row plan cannot "
                            "name a referent)")
        self._init = init

    def _init_ops(self, value) -> tuple:
        return ((INIT_REF, self._id(), REF_NONE),), ()

    def __set__(self, obj, value) -> None:
        self._store(obj, self._validate(value))
        if self._part_key and "_nslot" not in obj.__dict__:
            bump_part_gen()     # a row-less store: at once (_set_row's twin)

    def _set_row(self, obj, h, value) -> None:
        self._write(obj, h, value)
        if self._part_key:
            bump_part_gen()

    def _get_slow(self, obj, owner=None):
        if obj is None:
            return self
        if _owned_pending and "_nslot" in obj.__dict__ \
                and _get_ident() != _MAIN_IDENT:
            obj = _queued_view(self, obj)     # read-your-writes (§5.4)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            try:
                t = _h.combat_get_ref(h, self._id())
            except ValueError:
                t = None            # stale: the dict copy, if any
            if t is not None:
                if t >= 0:
                    return _h.combat_row_object(t)
                if t == REF_NONE:
                    return None
                try:
                    return d[self._keep]    # -2: the referent, kept
                except KeyError:
                    return self._off_row(d)
        try:
            return d[self._name]
        except KeyError:
            return self._off_row(d)

    # The C base's read (Stage 7b): the row path in C, else _get_slow.
    __get__ = _h.OwnedDescr.__get__

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is OwnedRef._get_slow \
                and cls._id is _OwnedRefKind._id:
            return _C_REF, 0
        return _C_NEVER, 0

    def _row_referent(self, obj, h):
        """What row `h` names, as a read gives it (ValueError: stale)."""
        t = _h.combat_get_ref(h, self._id())
        if t >= 0:
            return _h.combat_row_object(t)
        if t == REF_NONE:
            return None
        return obj.__dict__.get(self._keep)

    def _handle(self, value) -> int:
        if value is None:
            return REF_NONE
        if self._lazy and _slot_of(value) is None and _is_property(value):
            register(value, "Property")
        return _handle_of(value, self._target)

    def _write(self, obj, h, value) -> None:
        t = self._handle(value)
        # A stale holder or referent raises ValueError, nothing written
        # (Stage 3e; before it a stale referent was dropped).
        _h.combat_set_ref(h, self._id(), t)
        d = obj.__dict__
        d.pop(self._name, None)
        if value is None:
            d.pop(self._keep, None)
        else:
            d[self._keep] = value   # liveness; at a -2 entry, the read

    def _hand_back(self, obj, h) -> None:
        d = obj.__dict__
        t = _h.combat_get_ref(h, self._id())
        keep = d.pop(self._keep, None)  # __dict__[name] holds it from here
        if t == REF_UNREPRESENTABLE:
            if keep is not None:
                d[self._name] = keep
            return
        d[self._name] = None if t == REF_NONE else _h.combat_row_object(t)


class OwnedMountRef(OwnedRef):
    """A ship's subsystem slot the row OWNS (`_hull`, `_phaser_system`, ...;
    native App layer Stage 7b, spec 2026-11-18 §4; our design): an
    OwnedRef("Subsystem") whose ASSIGNMENT also re-pushes the ship's mount
    order when the slot's identity changes (the old NativeMountRefField's
    rule: the same object again pushes none), and with `arriving=True`
    (`_warp_engine_subsystem`, the old WarpSlotField) the ship's
    `arriving` flag on every assignment. Both side effects run in
    `_set_row`: at the assignment on the main thread, or in the SAME queued
    item as the write off it; registration's push makes neither (a ship's
    mount order is pushed once its rows exist: _push_pending)."""

    def __init__(self, target: str = "Subsystem", key=None,
                 arriving: bool = False) -> None:
        super().__init__(target, key)
        self._arriving = arriving

    def _set_row(self, obj, h, value) -> None:
        old = self._row_referent(obj, h)
        self._write(obj, h, value)
        if old is not value:
            push_mount_order(obj)
        if self._arriving:
            push_arriving(obj)


_NO_MEMBER = object()


class OwnedRefList(_OwnedRefKind):
    """An ordered list of references the row OWNS (native App layer Stage
    3b, spec §3.2 and §3.3; our design): `WeaponSystem._target_list`.

    Reads a TUPLE of objects (SDK readers -- IsInTargetList, GetNumTargets
    -- only read; an in-place edit raises). Each member is its handle in
    the row; a member the mirror cannot name is -2 there and kept, in
    order, in the `__dict__` side list `<name>_unnamed`, which the getter
    draws from at each -2 (SDK-forced: the list reads back the objects it
    was given). forget_rows hands back a list.

    The members written are also kept alive in `<name>_keep`
    (_OwnedRefKind).

    ⚠️ A C++ writer may remove or reorder named members, never a -2 one:
    the side list is matched to the -2 entries by order alone. A read that
    finds the counts differ leaves every -2 member out rather than guess,
    counted (owned_ref_counts()["ref_list_mismatch"]) and logged once per
    field (our design)."""

    def __init__(self, target: str, key=None, init=NO_INIT) -> None:
        super().__init__(target, list, key)
        if init is not NO_INIT and tuple(init) != ():
            raise TypeError("an OwnedRefList's init is empty (a row plan "
                            "cannot name a member)")
        self._init = init

    def _init_ops(self, value) -> tuple:
        return ((INIT_IDS, self._id(), ()),), ()

    def __set_name__(self, owner, name) -> None:
        super().__set_name__(owner, name)
        self._side = name + "_unnamed"

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is OwnedRefList._get_slow \
                and cls._members is OwnedRefList._members \
                and cls._tidy is OwnedRefList._tidy:
            return _C_REFLIST, 0
        return _C_NEVER, 0

    def _c_extra(self) -> tuple:
        return (self._side, self._keep)

    def _get_slow(self, obj, owner=None):
        if obj is None:
            return self
        if _owned_pending and "_nslot" in obj.__dict__ \
                and _get_ident() != _MAIN_IDENT:
            obj = _queued_view(self, obj)     # read-your-writes (§5.4)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            try:
                ids = _h.combat_get_ids(h, self._id())
            except ValueError:
                pass            # a stale handle: the dict copy, if any
            else:
                if not ids or (self._side in d
                               and REF_UNREPRESENTABLE not in ids):
                    self._tidy(d, ids)
                return self._members(ids, d.get(self._side, ()))
        try:
            return d[self._name]
        except KeyError:
            return self._off_row(d)

    # The C base's read (Stage 7b Task 6b): the row path with no -2 member
    # and nothing to tidy in C, else _get_slow.
    __get__ = _h.OwnedDescr.__get__

    def _tidy(self, d, ids) -> None:
        """A kernel cleared the list (K1's and K2's StopFiring write an
        empty one): the side list no -2 entry draws from, and the keep of
        a list now empty, name objects nothing lists any more. Dropped on
        this read, so they are not kept alive until the next Python write
        (our design; a pruned but non-empty list keeps its keep, bounded by
        that write)."""
        if REF_UNREPRESENTABLE not in ids:
            d.pop(self._side, None)
        if not ids:
            d.pop(self._keep, None)

    def _members(self, ids, unnamed) -> tuple:
        """The row's ids as objects: a handle's row_object (a collected
        one is left out), each -2 the next of `unnamed` (None included).
        When the -2 entries and `unnamed` differ in number, the -2 members
        are all left out (none is guessed), counted and logged once. A row
        with no -2 left beside a side list is a kernel's clear (K1's and
        K2's StopFiring write an empty list; the kernels never remove a -2
        entry otherwise, Task 8 verified): the side list is stale, not a
        mismatch (our design; _tidy drops it)."""
        n_unnamed = sum(1 for t in ids if t == REF_UNREPRESENTABLE)
        unnamed_ok = n_unnamed == len(unnamed) or n_unnamed == 0
        if not unnamed_ok:
            _owned_ref_counts["ref_list_mismatch"] += 1
            _log_once(("ref_list_mismatch", self._name),
                      "an owned ref list (%s) holds a different number of "
                      "unnamed (-2) entries than its side list: a C++ "
                      "write removed or added one; its unnamed members "
                      "read as absent" % self._name)
        it = iter(unnamed)
        out = []
        for t in ids:
            if t == REF_UNREPRESENTABLE:
                if not unnamed_ok:
                    continue
                x = next(it, _NO_MEMBER)
            else:
                x = _h.combat_row_object(t)
                if x is None:
                    continue
            if x is not _NO_MEMBER:
                out.append(x)
        return tuple(out)

    def _validate(self, value):
        """Any iterable (each member is a handle or -2); anything else
        raises TypeError (Stage 3e)."""
        try:
            iter(value)
        except TypeError as e:
            raise _cannot_hold(self, value, e) from None
        return value

    def _write(self, obj, h, value) -> None:
        values = list(value)
        ids = [_handle_of(v, self._target) for v in values]
        if self._key == "_children":
            # `_children_gen` (native_render_feed's glow item re-checks a
            # controller's region classes): every write, registration's
            # included; a queued one at the drain.
            global _children_gen
            _children_gen += 1
        _h.combat_set_ids(h, self._id(), ids)
        unnamed = [v for v, t in zip(values, ids) if t == REF_UNREPRESENTABLE]
        d = obj.__dict__
        if unnamed:
            d[self._side] = unnamed
        else:
            d.pop(self._side, None)
        if values:
            d[self._keep] = tuple(values)   # liveness only, never read
        else:
            d.pop(self._keep, None)

    def _hand_back(self, obj, h) -> None:
        d = obj.__dict__
        if self._name not in d:
            ids = _h.combat_get_ids(h, self._id())
            d[self._name] = list(self._members(ids, d.get(self._side, ())))
        d.pop(self._side, None)
        d.pop(self._keep, None)     # __dict__[name] holds them from here


class OwnedOffset(_OwnedAggregate):
    """An aim offset the row OWNS (native App layer Stage 3b, spec §3.2;
    our design): `_target_offset`, `_held_offset`, in the OFFSET encoding:
    a TGPoint3 pushes its three components, anything else (None, a plain
    tuple) pushes "unset", as every reader's `isinstance(offset, TGPoint3)`
    already reads it. Reads a FRESH TGPoint3 built at the getter (programme
    §5.4: points stay Python values), or None; so a caller editing the
    point it got changes nothing. forget_rows hands back a TGPoint3 or
    None."""

    __get__ = _h.OwnedDescr.__get__     # the C base's read (Stage 7b 6b)

    def __init__(self, key=None) -> None:
        super().__init__(OFFSET, key)

    def _c_shape(self) -> tuple:
        # None (an unset row) or a fresh TGPoint3: an optional point.
        cls = type(self)
        if cls._get_slow is _OwnedAggregate._get_slow \
                and cls._read_view is OwnedOffset._read:
            return _C_POINT, 1
        return _C_NEVER, 0

    def _validate(self, value):
        """`value`, or TypeError for a TGPoint3 whose components float()
        refuses (raised before anything is written: final fix wave)."""
        try:
            NativeField._encode(self, value)
        except (TypeError, ValueError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None
        return value

    def _read(self, h):
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        xyz = _h.combat_get_offset(h, f)
        return None if xyz is None else TGPoint3(*xyz)

    _read_view = _read

    def _write(self, obj, h, value) -> None:
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        _h.combat_set_fv(h, f, NativeField._encode(self, value))


class _OwnedValue(_OwnedAggregate):
    """A value the row OWNS whose write is VALIDATED (native App layer Stage
    3c, spec section 4.1; our design): a value of the wrong shape raises
    TypeError at the assignment, with or without a row, and changes nothing
    (before Stage 3e the 3a/3b aggregates dropped the object instead). With
    a row the row is the only copy; with none it is a
    plain `__dict__` attribute holding the normalised value. A subclass
    supplies `_validate(value)` (the normalised value, or TypeError),
    `_read(h)` and `_write(h, value)`."""

    def _validate(self, value):
        raise NotImplementedError

    def __set__(self, obj, value) -> None:
        value = self._validate(value)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is None:
            d[self._name] = value
        elif _get_ident() != _MAIN_IDENT:
            _queue_owned(obj, _push_owned_queued, (self, value), self._name)
        else:
            self._set_row(obj, h, value)

    def _push(self, obj, h, value) -> None:
        # A validated value always encodes: a ValueError is a stale handle,
        # and raises (Stage 3e).
        self._write(h, value)

    _push_scalar = _push

    def _release(self, obj, h) -> None:
        obj.__dict__.pop(self._name, None)


class OwnedPoint(_OwnedValue):
    """A TGPoint3 the row OWNS (`_velocity`, `_current_angular_velocity`,
    `_drift_velocity`...). Reads a FRESH TGPoint3 per read (programme 5.4:
    points stay Python values; editing a returned point changes nothing, so
    a writer writes a whole value), or None when `optional` and unset -- with
    or without a row (a row-less object that never set it reads None too,
    so every reader sees one behaviour). The setter takes a TGPoint3 whose
    components are ints or floats (None too when `optional`) and raises
    TypeError otherwise, unlike OwnedOffset, which maps any non-TGPoint3 to
    "unset". A non-optional field the row holds as unset reads
    AttributeError, as a never-set attribute. A row holding the point as
    unrepresentable (point-or-none state 2: only a direct native write can
    make one) reads TypeError, saying so: never a stale handle's fall back to
    the dict, and never None.

    `part_key=True` (`ShipSubsystem._position`: part_for_mount keys on the
    mount point; Stage 7b, spec 2026-11-18 §4 and trap §6.2; our design):
    every assignment bumps the part-map generation (bump_part_gen; the old
    PartKeyField's rule), the same value again included, so every slot
    resolved before it reads stale. The bump follows the row write: at the
    assignment on the main thread, in the SAME queued item off it (so a slot
    resolved between the write and the drain is the old value at the old
    generation), at once for a row-less store. A refused value and
    registration's push bump nothing."""

    # The C base's read (Stage 7b): the row path in C, else _get_slow.
    __get__ = _h.OwnedDescr.__get__

    def __init__(self, key=None, optional: bool = False,
                 part_key: bool = False) -> None:
        super().__init__(OFFSET, key)
        self._optional = optional
        self._part_key = part_key

    def __set__(self, obj, value) -> None:
        _OwnedValue.__set__(self, obj, value)
        if self._part_key and "_nslot" not in obj.__dict__:
            bump_part_gen()     # a row-less store: at once (_set_row's twin)

    def _set_row(self, obj, h, value) -> None:
        self._write(h, value)
        if self._part_key:
            bump_part_gen()

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is _OwnedAggregate._get_slow \
                and cls._read is OwnedPoint._read \
                and cls._read_view is OwnedPoint._read:
            return _C_POINT, 1 if self._optional else 0
        return _C_NEVER, 0

    def _validate(self, value):
        try:
            if value is None:
                if self._optional:
                    return None
                raise TypeError("%s is not optional" % self._name)
            if not isinstance(value, TGPoint3):
                raise TypeError("not a TGPoint3: %r" % type(value).__name__)
            for c in (value.x, value.y, value.z):
                # As OwnedOptTuple: a number, never a numeric string.
                if isinstance(c, (str, bytes)) \
                        or not isinstance(c, (int, float)):
                    raise TypeError("TGPoint3 component is not a number: %r"
                                    % type(c).__name__)
        except TypeError as e:
            raise _cannot_hold(self, value, e) from None
        return value

    def _off_row(self, d):
        if self._optional and "_nslot" not in d:
            return None             # never set, no row: unset reads None
        raise AttributeError(self._name) from None

    def _read(self, h):
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        p = _h.combat_get_point(h, f)       # a fresh TGPoint3, built in C++
        if p is None and not self._optional:
            raise AttributeError(self._name)
        return p

    _read_view = _read

    def _write(self, h, value) -> None:
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        _h.combat_set_fv(
            h, f, [] if value is None
            else [float(value.x), float(value.y), float(value.z)])

    def _hand_back(self, obj, h) -> None:
        try:
            super()._hand_back(obj, h)
        except (AttributeError, TypeError):
            # A non-optional field the row holds unset, or an unrepresentable
            # point (state 2): no Python value stands for either.
            pass


class OwnedOptTuple(_OwnedValue):
    """None, or an `n`-tuple of floats, the row OWNS (`_motion_vel` n=4,
    `_acceleration` n=3; a FloatList field, [] = None). Reads None or a
    tuple of floats (immutable: an in-place edit raises). The setter takes
    None or an n-sequence (list or tuple) of ints and floats, stored as
    floats, and raises TypeError otherwise."""

    # The C base's read (Stage 7b Task 6b). OwnedOptView keeps its own
    # `__get__`, which calls this one; OwnedOptFloat's `_read` is its own,
    # so it is never armed (the slow body reads).
    __get__ = _h.OwnedDescr.__get__

    def __init__(self, n: int, key=None) -> None:
        super().__init__(list, key)
        self._n = n

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is _OwnedAggregate._get_slow \
                and cls._read_view is OwnedOptTuple._read:
            return _C_FLOATS, 1
        return _C_NEVER, 0

    def _validate(self, value):
        if value is None:
            return None
        try:
            if type(value) not in (list, tuple) or len(value) != self._n:
                raise TypeError("%s needs None or %d numbers"
                                % (self._name, self._n))
            out = []
            for x in value:
                if isinstance(x, (str, bytes)) \
                        or not isinstance(x, (int, float)):
                    raise TypeError("not a number: %r" % type(x).__name__)
                out.append(float(x))
        except (TypeError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None
        return tuple(out)

    def _read(self, h):
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        v = _h.combat_get_floats(h, f)
        return tuple(v) if v else None

    _read_view = _read

    def _write(self, h, value) -> None:
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        _h.combat_set_floats(h, f, [] if value is None else list(value))


class OwnedOptView(OwnedOptTuple):
    """None, or an `n`-tuple of floats the row OWNS, read back as a FRESH
    view object (native App layer Stage 4d Task 5; our design):
    WarpEngineSubsystem._dewarp_drive, a `_DewarpDrive` (n=16). A write
    takes None or an object `encode` turns into n numbers (anything else
    raises TypeError at the setter, with or without a row, and changes
    nothing); a read is None or `view(tuple)`, with or without a row (the
    dict holds the normalised tuple when there is none). Since every read
    is a fresh object, an edit of one changes nothing: a writer writes a
    whole value."""

    def __init__(self, n: int, encode, view, key=None) -> None:
        super().__init__(n, key)
        self._encode_value = encode
        self._view = view

    def _validate(self, value):
        if value is None:
            return None
        try:
            items = self._encode_value(value)
        except (AttributeError, TypeError, ValueError) as e:
            raise _cannot_hold(self, value, e) from None
        return super()._validate(tuple(items))

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        v = super().__get__(obj, owner)
        return None if v is None else self._view(v)


class OwnedOptFloat(OwnedOptTuple):
    """None, a float, or ABSENT, the row OWNS (native App layer Stage 4d
    Task 5; our design): WarpEngineSubsystem._transition_remaining, which
    the native warp-state step writes. The row is a FloatList ([] None,
    [value]) with a presence flag `<key>_set` beside it that any write of
    the field sets (mirror.cc derive_after_floats, so a native write is a
    write). Never written (or ``del``-ed), a read raises AttributeError as
    a plain attribute's; ``del`` writes None, then clears the flag;
    forget_rows hands back the float or None, or nothing for an absent one.
    A write takes None or a number (not a string or bytes), stored as a
    float; anything else raises TypeError at the setter. With no row it is
    a plain __dict__ attribute (a ``del`` reaches only the dict)."""

    def __init__(self, key=None) -> None:
        super().__init__(1, key)
        self._set_fid = None

    def __set_name__(self, owner, name) -> None:
        super().__set_name__(owner, name)
        self._set_key = self._key + "_set"

    def _validate(self, value):
        if value is None:
            return None
        if isinstance(value, (str, bytes)) or not isinstance(value,
                                                             (int, float)):
            raise _cannot_hold(self, value, "needs None or a number")
        try:
            return float(value)
        except OverflowError as e:
            raise _cannot_hold(self, value, e) from None

    def _present(self, h) -> bool:
        """Row `h`'s presence flag (ValueError: a stale handle)."""
        f = self._set_fid
        if f is None:
            f = self._set_fid = (_fid(self._set_key), _push_code("PUSH_INT"))
        return bool(_h.combat_get_scalar(h, f[0], f[1]))

    def _read(self, h):
        """None or the float, or AttributeError while absent (ValueError:
        stale)."""
        if not self._present(h):
            raise AttributeError(self._name)
        v = super()._read(h)
        return None if v is None else v[0]

    _read_view = _read

    def _write(self, h, value) -> None:
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        _h.combat_set_floats(h, f, [] if value is None else [value])

    def _hand_back(self, obj, h) -> None:
        try:
            super()._hand_back(obj, h)
        except AttributeError:
            pass                    # absent: it stays absent

    def __delete__(self, obj) -> None:
        d = obj.__dict__
        h = d.get("_nslot")
        if h is None:
            try:
                del d[self._name]
            except KeyError:
                raise AttributeError(self._name) from None
            return
        if _get_ident() != _MAIN_IDENT:
            _queue_owned(obj, _delete_owned_queued, self, self._name)
            return
        self._delete_row(obj, h)

    def _delete_row(self, obj, h) -> None:
        if not self._present(h):
            raise AttributeError(self._name)
        self._write(h, None)
        _h.combat_set_i(h, self._set_fid[0], 0)


class TurnGoalSetpoint(OwnedPoint):
    """ShipClass._target_angular_velocity_setpoint: an optional OwnedPoint
    whose every Python write clears `_turn_goal_owns_setpoint` (native App
    layer Stage 3c, spec section 4.1; our design). Python's step steered a
    stored goal only while ``goal[1] is setpoint``; fresh-copy reads end
    identity, so the relation is the row bit, and a rebind of the setpoint
    by anyone but the goal's steering (ShipClass._steer_turn_goal, which
    sets the bit after its write; kernel M's steer, which sets it in C++)
    is no goal's, as a new object was not goal[1]."""

    def __set__(self, obj, value) -> None:
        super().__set__(obj, value)
        obj._turn_goal_owns_setpoint = False


# ── Stage 7b kinds (spec 2026-11-18 §4; our design) ─────────────────────────
# The owned kinds the static config families convert to. Each is an
# OwnedField subclass (so _owned_fields_of, hand_back_owned and _row_state
# see it), refuses a value its row cannot hold through _cannot_hold (counted
# in setter_refusals()), reads a FRESH immutable value, and with no row is a
# plain __dict__ attribute holding the normalised value.

def _numbers(value, n: int, what: str) -> tuple:
    """`value` as an n-tuple of floats: a list or tuple of n ints and floats
    (never a str). TypeError otherwise."""
    if type(value) not in (list, tuple) or len(value) != n:
        raise TypeError("%s needs %d numbers, not %r"
                        % (what, n, type(value).__name__))
    out = []
    for x in value:
        if isinstance(x, (str, bytes)) or not isinstance(x, (int, float)):
            raise TypeError("not a number: %r" % type(x).__name__)
        out.append(float(x))
    return tuple(out)


class OwnedVecTuple(_OwnedValue):
    """An n-tuple of floats over a Vec3 (n=3: MetaNebula `_fbm`, `_seed`)
    or Vec4 (n=4: a beam's `_outer_shell_color`, `_inner_core_color`) row
    field. Reads a tuple of floats. A write takes a list or tuple of n ints
    and floats (None too when `optional`); anything else is refused. A
    non-optional field the row holds unset (never written) reads
    AttributeError; an optional one reads None, with or without a row
    (`_seed`: None is "not derived yet")."""

    __get__ = _h.OwnedDescr.__get__     # the C base's read (Stage 7b 6b)

    def __init__(self, n: int, key=None, optional: bool = False) -> None:
        super().__init__(list, key)
        self._n = n
        self._optional = optional

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is _OwnedAggregate._get_slow \
                and cls._read_view is OwnedVecTuple._read:
            return _C_VEC, 1 if self._optional else 0
        return _C_NEVER, 0

    def _validate(self, value):
        if value is None and self._optional:
            return None
        try:
            if value is None:
                raise TypeError("%s is not optional" % self._name)
            return _numbers(value, self._n, self._name)
        except (TypeError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None

    def _off_row(self, d):
        if self._optional and "_nslot" not in d:
            return None
        raise AttributeError(self._name) from None

    def _read(self, h):
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        v = _h.combat_get_vec(h, f)
        if v is None and not self._optional:
            raise AttributeError(self._name)
        return v

    _read_view = _read

    def _write(self, h, value) -> None:
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        _h.combat_set_fv(h, f, [] if value is None else list(value))

    def _hand_back(self, obj, h) -> None:
        try:
            super()._hand_back(obj, h)
        except AttributeError:
            pass                    # never written: it stays absent


class OwnedIds(_OwnedAggregate):
    """An id list (`list`: SensorSubsystem `_probe_ids`) or set (`set`:
    `_known_objects`) the row owns. Reads a tuple / a frozenset (an
    in-place edit raises: assign the whole value). A write takes an
    iterable of ints within int64; anything else is refused. `contains`
    answers membership from the row without building the container."""

    __get__ = _h.OwnedDescr.__get__     # the C base's read (Stage 7b 6b)

    def __init__(self, type_, key=None) -> None:
        if type_ not in (list, set):
            raise TypeError("OwnedIds is list or set")
        super().__init__(type_, key)

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is _OwnedAggregate._get_slow \
                and cls._read_view is OwnedIds._read:
            return _C_IDS, 0 if self._type is list else 1
        return _C_NEVER, 0

    def _validate(self, value):
        try:
            ids = []
            for i in value:
                if not isinstance(i, int):
                    raise TypeError("not an int id: %r" % type(i).__name__)
                _int64(i)
                ids.append(int(i))
        except (TypeError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None
        return tuple(ids) if self._type is list else frozenset(ids)

    def _read(self, h):
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        ids = _h.combat_get_ids(h, f)
        return ids if self._type is list else frozenset(ids)

    _read_view = _read

    def _write(self, obj, h, value) -> None:
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        _h.combat_set_ids(h, f, list(value))

    def contains(self, obj, id_) -> bool:
        """`id_ in obj.<field>`, answered from the row (combat_ids_contains)
        for an exact int; any other value, or no row, by `in` on the
        read."""
        h = obj.__dict__.get("_nslot")
        if h is not None and type(id_) is int \
                and -_INT64_LIMIT <= id_ < _INT64_LIMIT \
                and not (_owned_pending and _get_ident() != _MAIN_IDENT):
            f = self._fast
            if f is None:
                f = self._fast = _fid(self._key)
            try:
                return _h.combat_ids_contains(h, f, id_)
            except ValueError:
                pass                # a stale handle: the dict copy
        return id_ in self.__get__(obj)


class OwnedClassDefault(OwnedScalar):
    """A class constant an instance may override, the row OWNS
    (PoweredSubsystem.POWER_MODE, DRAWS_DIRECT_FROM_MAIN, the cloak's
    CLOAK_RESERVE_DRAIN_PER_SECOND: the native power piece reads them per
    consumer). Read on the CLASS it is the constant `default`. On an
    instance it is the row's value: registration pushes `default` when the
    instance has no override (_push_all), an instance write writes the row
    (validated as OwnedScalar), and `del` pushes `default` again. With no
    row it is the instance's override, else `default`; `del` removes the
    override (AttributeError when there is none). A subclass with its own
    default declares its own OwnedClassDefault."""

    def __init__(self, type_, default, key=None) -> None:
        super().__init__(type_, key)
        self._absent = default

    def _get_slow(self, obj, owner=None):
        if obj is None:
            return self._absent
        return OwnedField._get_slow(self, obj, owner)

    def _hand_back(self, obj, h) -> None:
        """Only an actual instance override goes back to __dict__: a row
        value equal to the class default stays a class read (7b final
        review N6; an explicit override equal to the default is not told
        from none, as the row holds one value)."""
        d = obj.__dict__
        if self._name not in d:
            v = self._read(h)
            if v != self._absent:
                d[self._name] = v

    # The C base's read: an instance's row path in C; the class read and
    # every other case are _get_slow (its row path is OwnedField's).
    __get__ = _h.OwnedDescr.__get__

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is OwnedClassDefault._get_slow \
                and cls._read is OwnedField._read:
            sub = _C_SCALARS.get(getattr(self, "_scalar", None))
            if sub is not None:
                return _C_SCALAR, sub
        return _C_NEVER, 0

    def _off_row(self, d):
        return self._absent

    def __delete__(self, obj) -> None:
        d = obj.__dict__
        h = d.get("_nslot")
        if h is None:
            try:
                del d[self._name]
            except KeyError:
                raise AttributeError(self._name) from None
            return
        if _get_ident() != _MAIN_IDENT:
            _queue_owned(obj, _push_owned_queued, (self, self._absent),
                        self._name)
            return
        self._set_row(obj, h, self._absent)


class OwnedSlotMap(_OwnedRefKind):
    """TorpedoSystem._ammo_by_slot, a {slot: ammo} dict the row OWNS, as
    the interleaved ids [slot, Ammo handle, ...] in dict order (-1: a slot
    holding None; -2: an ammo the mirror cannot name, kept in order in the
    side dict `<name>_unnamed` {slot: ammo}, spec §5.1). Reads a FRESH dict
    (editing it changes nothing: assign the whole value). `_lookup(obj,
    slot)` is the dict's `.get(slot)` from the row, with no dict built. A
    write takes a mapping whose slots are ints within int64; anything else
    is refused. The ammo written is kept alive in `<name>_keep`."""

    def __init__(self, target: str = "Ammo", key=None) -> None:
        super().__init__(target, list, key)

    def __set_name__(self, owner, name) -> None:
        super().__set_name__(owner, name)
        self._side = name + "_unnamed"

    def _validate(self, value):
        try:
            out = {}
            for slot, ammo in value.items():
                if not isinstance(slot, int):
                    raise TypeError("not an int slot: %r"
                                    % type(slot).__name__)
                _int64(slot)
                out[int(slot)] = ammo
        except (TypeError, OverflowError, AttributeError) as e:
            raise _cannot_hold(self, value, e) from None
        return out

    def _get_slow(self, obj, owner=None):
        if obj is None:
            return self
        if _owned_pending and "_nslot" in obj.__dict__ \
                and _get_ident() != _MAIN_IDENT:
            obj = _queued_view(self, obj)     # read-your-writes (§5.4)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            try:
                return self._read_dict(obj, h)
            except ValueError:
                pass                # a stale handle: the dict copy, if any
        try:
            return dict(d[self._name])
        except KeyError:
            return self._off_row(d)

    # The C base's read (Stage 7b Task 6b): a map with no -2 ammo in C,
    # else _get_slow.
    __get__ = _h.OwnedDescr.__get__

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is OwnedSlotMap._get_slow \
                and cls._read_dict is OwnedSlotMap._read_dict \
                and cls._resolve is OwnedSlotMap._resolve:
            return _C_SLOTMAP, 0
        return _C_NEVER, 0

    def _c_extra(self) -> tuple:
        return (self._side,)

    @staticmethod
    def _resolve(t, slot, side):
        if t == REF_NONE:
            return None
        if t == REF_UNREPRESENTABLE:
            return side.get(slot)
        return _h.combat_row_object(t)

    def _read_dict(self, obj, h) -> dict:
        """The row's map as a fresh dict (ValueError: a stale handle)."""
        ids = _h.combat_get_ids(h, self._id())
        side = obj.__dict__.get(self._side, {})
        return {ids[i]: self._resolve(ids[i + 1], ids[i], side)
                for i in range(0, len(ids), 2)}

    def _write(self, obj, h, value) -> None:
        ids, unnamed = [], {}
        for slot, ammo in value.items():
            t = REF_NONE if ammo is None else _handle_of(ammo, self._target)
            ids.append(slot)
            ids.append(t)
            if t == REF_UNREPRESENTABLE:
                unnamed[slot] = ammo
        _h.combat_set_ids(h, self._id(), ids)
        d = obj.__dict__
        if unnamed:
            d[self._side] = unnamed
        else:
            d.pop(self._side, None)
        if value:
            d[self._keep] = dict(value)     # liveness only
        else:
            d.pop(self._keep, None)

    def _lookup(self, obj, slot):
        """`obj.<field>.get(slot)` with no dict built (one binding call)."""
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None \
                and not (_owned_pending and _get_ident() != _MAIN_IDENT):
            try:
                ids = _h.combat_get_ids(h, self._id())
            except ValueError:
                pass                # a stale handle: the dict copy
            else:
                for i in range(0, len(ids), 2):
                    if ids[i] == slot:
                        return self._resolve(ids[i + 1], slot,
                                             d.get(self._side, {}))
                return None
        return self.__get__(obj).get(slot)

    def _hand_back(self, obj, h) -> None:
        d = obj.__dict__
        if self._name not in d:
            d[self._name] = self._read_dict(obj, h)
        d.pop(self._side, None)
        d.pop(self._keep, None)


class OwnedHullBox(_OwnedValue):
    """ShipClass._shield_hull_box, the row OWNS: None, or
    ``((cx, cy, cz), (hx, hy, hz))``, in the two Vec3 fields
    `_shield_hull_box_center` / `_shield_hull_box_half` with `hull_box_set`
    (spec §8.4). Reads None or that shape as floats, with or without a row,
    never written included (so `hasattr` is always true). A write takes None
    or exactly that shape (two lists or tuples of three ints and floats);
    anything else is refused (the old "malformed reads unset" is gone).
    ``del`` writes None. The degenerate-extent and scale rules stay in the
    reader (combat._hull_box_for)."""

    __get__ = _h.OwnedDescr.__get__     # the C base's read (Stage 7b 6b)

    def __init__(self) -> None:
        super().__init__(None, "_shield_hull_box_center")

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is _OwnedAggregate._get_slow \
                and cls._read_view is OwnedHullBox._read:
            return _C_HULLBOX, 0
        return _C_NEVER, 0

    def _c_extra(self) -> tuple:
        return (_fid("_shield_hull_box_half"), _fid("hull_box_set"))

    def _validate(self, value):
        if value is None:
            return None
        try:
            if type(value) not in (list, tuple) or len(value) != 2:
                raise TypeError("needs (centre, half extents)")
            return (_numbers(value[0], 3, "a hull box centre"),
                    _numbers(value[1], 3, "a hull box half extent"))
        except (TypeError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None

    def _off_row(self, d):
        return None

    def _read(self, h):
        if not _h.combat_get_scalar(h, _fid("hull_box_set"),
                                    _push_code("PUSH_INT")):
            return None
        return (_h.combat_get_vec(h, _fid("_shield_hull_box_center")),
                _h.combat_get_vec(h, _fid("_shield_hull_box_half")))

    _read_view = _read

    def _write(self, h, value) -> None:
        c, hh = ((0.0,) * 3, (0.0,) * 3) if value is None else value
        _h.combat_set_fv(h, _fid("_shield_hull_box_center"), list(c))
        _h.combat_set_fv(h, _fid("_shield_hull_box_half"), list(hh))
        _h.combat_set_i(h, _fid("hull_box_set"), 0 if value is None else 1)

    def __delete__(self, obj) -> None:
        self.__set__(obj, None)


class OwnedSpheres(_OwnedValue):
    """MetaNebula._spheres, the row OWNS: reads a tuple of (x, y, z, r)
    float tuples (an in-place `append` raises: assign the whole value). A
    write takes a list or tuple of 4-sequences of ints and floats; anything
    else is refused."""

    __get__ = _h.OwnedDescr.__get__     # the C base's read (Stage 7b 6b)

    def __init__(self) -> None:
        super().__init__(list, "spheres")

    def _c_shape(self) -> tuple:
        cls = type(self)
        if cls._get_slow is _OwnedAggregate._get_slow \
                and cls._read_view is OwnedSpheres._read:
            return _C_SPHERES, 0
        return _C_NEVER, 0

    def _validate(self, value):
        try:
            if type(value) not in (list, tuple):
                raise TypeError("needs a list of spheres, not %r"
                                % type(value).__name__)
            return tuple(_numbers(sp, 4, "a sphere") for sp in value)
        except (TypeError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None

    def _read(self, h):
        return _h.combat_get_spheres(h)

    _read_view = _read

    def _write(self, h, value) -> None:
        _h.combat_set_spheres(h, list(value))


# ── Stage 7c kinds: a ship's control inputs (spec 2026-11-18 stage 7c §4.2-
# §4.4, §6; our design) ──────────────────────────────────────────────────────
# Like the 7b kinds: OwnedField subclasses (so _owned_fields_of,
# hand_back_owned and the ledger see them) that refuse a value the row cannot
# hold through _cannot_hold, and read a FRESH value.

class OwnedTargetRef(OwnedRef):
    """ShipClass._target, the row OWNS (Stage 7c, spec §6): an OwnedRef over
    the Object row's `ship_target` whose every write also writes
    `has_target`, the referent's Python truth (`1 if value else 0`: a -2
    referent's `__bool__` is Python's, so the truth is computed where the
    value is). A value with no truth value (a raising `__bool__`) is refused
    at the setter, TypeError, counted; the write takes the truth FIRST, so
    one that raises there (at a queued write's drain) writes nothing.
    Registration's push writes both. The read is
    OwnedRef's (the C base's): a registered referent comes back from the row
    object table as the same object, a -2 one from the keep, so SetTarget's
    `is not old_target` compare holds (SDK-forced: GetTarget returns what
    SetTarget resolved)."""

    def __init__(self, target: str = "Object", key: str = "ship_target",
                 truth_key: str = "has_target") -> None:
        super().__init__(target, key)
        self._truth_key = truth_key
        self._truth_fid = None

    def _validate(self, value):
        """`value`, or TypeError (counted) for one with no truth value: the
        row cannot hold its has_target (as OwnedScalar(bool) refuses it)."""
        try:
            bool(value)
        except (TypeError, ValueError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None
        return value

    def _write(self, obj, h, value) -> None:
        truth = 1 if value else 0
        f = self._truth_fid
        if f is None:
            f = self._truth_fid = _fid(self._truth_key)
        super()._write(obj, h, value)   # the ref and the keep (or raises)
        _h.combat_set_i(h, f, truth)


def _speed_row(value) -> list:
    """OwnedSpeedSetpoint's row encoding of `value`: [] for None, else
    [speed, dx, dy, dz, frame]. TypeError (or the ValueError, AttributeError
    or OverflowError the unpacking or float() raises) for a value the row
    cannot hold: not a 3-item sequence, a speed that is not exactly a float,
    a direction without .x/.y/.z that float() takes, a frame that is not an
    int, a bool or an integral float exactly representable as a double."""
    if value is None:
        return []
    speed, direction, frame = value
    if type(speed) is not float:
        raise TypeError("the speed is not a float: %r" % type(speed).__name__)
    dx = float(direction.x)
    dy = float(direction.y)
    dz = float(direction.z)
    t = type(frame)
    if t is int or t is bool:
        f = float(frame)
        if f != frame:
            raise TypeError("the frame %d is not exact as a double" % frame)
    elif t is float:
        if frame != frame or frame in (float("inf"), float("-inf")) \
                or frame != int(frame):
            raise TypeError("the frame is not integral: %r" % frame)
        f = frame
    else:
        raise TypeError("the frame is not a number: %r" % t.__name__)
    return [speed, dx, dy, dz, f]


class OwnedSpeedSetpoint(_OwnedValue):
    """ShipClass._speed_setpoint, kernel M's commanded speed, the row OWNS
    (Stage 7c, spec §4.2; our design): the FloatList `_speed_setpoint`, []
    for None or [speed, dx, dy, dz, frame]. Accepts None or a 3-item
    `(speed, direction, frame)` (`_speed_row`'s rule: SetSpeed's own
    `float()`, `TGPoint3(...)`, `int()` always meets it); refuses, counted,
    anything else -- an int, bool or str speed, a str or fractional frame --
    each of which the old SpeedSetpointField pushed as [0]*6 for kernel M to
    refuse. Reads a FRESH `(float, TGPoint3, int)`, or None, with or without
    a row."""

    def __init__(self, key=None) -> None:
        super().__init__(list, key)

    def _validate(self, value):
        try:
            return self._decode(_speed_row(value))
        except (TypeError, ValueError, AttributeError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None

    @staticmethod
    def _decode(v):
        if not v:
            return None
        return (v[0], TGPoint3(v[1], v[2], v[3]), int(v[4]))

    def _get_slow(self, obj, owner=None):
        if obj is None:
            return self
        if _owned_pending and "_nslot" in obj.__dict__ \
                and _get_ident() != _MAIN_IDENT:
            obj = _queued_view(self, obj)     # read-your-writes (7b §5.4)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            try:
                return self._read(h)
            except ValueError:
                pass            # a stale handle: the dict copy, if any
        try:
            v = d[self._name]
        except KeyError:
            return self._off_row(d)
        return self._fresh(v)     # a row-less value read as a fresh copy

    __get__ = _get_slow

    def _fresh(self, v):
        return self._decode(_speed_row(v))

    def _id(self) -> int:
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        return f

    def _read(self, h):
        return self._decode(_h.combat_get_floats(h, self._id()))

    _read_view = _read

    def _write(self, h, value) -> None:
        _h.combat_set_floats(h, self._id(), _speed_row(value))


def _goal_row(value) -> list:
    """OwnedTurnGoal's row encoding of `value` (the old TurnGoalField's
    encoding less its [0]): [] for None; [1, p] for `[("loc", p), None]`;
    [2, pf, pt, 0] for `[("dirs", pf, pt, None, None), None]`; [2, pf, pt,
    1, sf, st] with both secondaries; every point a TGPoint3 of floats
    (_goal_point). TypeError for anything else, the second slot not None
    included (the row holds no second slot)."""
    if value is None:
        return []
    if type(value) is not list or len(value) != 2 or value[1] is not None:
        raise TypeError("a turn goal is [spec, None]")
    spec = value[0]
    if type(spec) is not tuple or not spec or type(spec[0]) is not str:
        raise TypeError("the spec is not a (kind, ...) tuple")
    if spec[0] == "loc" and len(spec) == 2 and _goal_point(spec[1]):
        p = spec[1]
        return [1.0, p.x, p.y, p.z]
    if spec[0] != "dirs" or len(spec) != 5:
        raise TypeError("the spec is neither a loc nor a dirs goal")
    _kind, pf, pt, sf, st = spec
    if not (_goal_point(pf) and _goal_point(pt)):
        raise TypeError("a primary is not a TGPoint3 of floats")
    out = [2.0, pf.x, pf.y, pf.z, pt.x, pt.y, pt.z]
    if sf is None and st is None:
        return out + [0.0]
    if _goal_point(sf) and _goal_point(st):
        return out + [1.0, sf.x, sf.y, sf.z, st.x, st.y, st.z]
    raise TypeError("the secondaries are not both TGPoint3s of floats")


def _goal_of(v):
    """A fresh `[spec, None]` (or None) from a turn-goal row."""
    if not v:
        return None
    if v[0] == 1.0:
        return [("loc", TGPoint3(v[1], v[2], v[3])), None]
    pf = TGPoint3(v[1], v[2], v[3])
    pt = TGPoint3(v[4], v[5], v[6])
    if v[7] == 0.0:
        return [("dirs", pf, pt, None, None), None]
    return [("dirs", pf, pt, TGPoint3(v[8], v[9], v[10]),
             TGPoint3(v[11], v[12], v[13])), None]


class OwnedTurnGoal(OwnedSpeedSetpoint):
    """ShipClass._turn_goal, the stored turn goal kernel M steers, the row
    OWNS (Stage 7c, spec §4.3; our design): the FloatList `_turn_goal` in
    `_goal_row`'s encoding. Accepts None or `[spec, None]` of exactly that
    shape (`_begin_turn_goal` builds every point with TGPoint3(...), which
    float()s each component, so engine writes never refuse); refuses,
    counted, anything else (the old TurnGoalField pushed [0], which kernel M
    refused). Reads a FRESH `[spec, None]` (fresh points), with or without a
    row. Every write still clears `_turn_goal_owns_setpoint` (a new goal
    owns no setpoint until it steers one); a refused one clears nothing."""

    def __set__(self, obj, value) -> None:
        super().__set__(obj, value)
        obj._turn_goal_owns_setpoint = False

    def _validate(self, value):
        try:
            return _goal_of(_goal_row(value))
        except TypeError as e:
            raise _cannot_hold(self, value, e) from None

    def _fresh(self, v):
        return _goal_of(_goal_row(v))

    def _read(self, h):
        return _goal_of(_h.combat_get_floats(h, self._id()))

    _read_view = _read

    def _write(self, h, value) -> None:
        _h.combat_set_floats(h, self._id(), _goal_row(value))


class OwnedKept(_OwnedAggregate):
    """A field whose value is a Python object the row cannot hold (Stage 7c,
    spec §4.4, Q1; our design): the row holds what C++ reads (at least a
    presence), the object sits in `<name>_keep`. Read: presence 0 -> None
    (a keep beside it, which only a C++ write could leave, is dropped);
    presence 1 -> the keep, as itself (identity: dash.py's `is st.flight`).
    Write: the row values computed first (a raising truth test raises with
    nothing written), the row, then the keep stored (popped for None).
    Every value is accepted. Off the main thread a write is queued with its
    value. forget_rows hands the object back as `__dict__[name]`;
    registration moves it into the row and the keep. A subclass supplies
    `_present(h)` and `_row_write(h, value)`."""

    def __set_name__(self, owner, name) -> None:
        super().__set_name__(owner, name)
        self._keep = name + "_keep"

    def _id(self) -> int:
        f = self._fast
        if f is None:
            f = self._fast = _fid(self._key)
        return f

    def _present(self, h) -> bool:
        raise NotImplementedError

    def _row_write(self, h, value) -> None:
        raise NotImplementedError

    def _get_slow(self, obj, owner=None):
        if obj is None:
            return self
        if _owned_pending and "_nslot" in obj.__dict__ \
                and _get_ident() != _MAIN_IDENT:
            obj = _queued_view(self, obj)     # read-your-writes (7b §5.4)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            try:
                present = self._present(h)
            except ValueError:
                present = None      # a stale handle: the dict copy, if any
            if present is not None:
                if not present:
                    d.pop(self._keep, None)
                    return None
                try:
                    return d[self._keep]
                except KeyError:
                    return self._off_row(d)
        try:
            return d[self._name]
        except KeyError:
            return self._off_row(d)

    __get__ = _get_slow

    def _write(self, obj, h, value) -> None:
        self._row_write(h, value)
        d = obj.__dict__
        d.pop(self._name, None)
        if value is None:
            d.pop(self._keep, None)
        else:
            d[self._keep] = value

    def _hand_back(self, obj, h) -> None:
        d = obj.__dict__
        present = self._present(h)      # ValueError: stale, nothing read
        keep = d.pop(self._keep, None)  # __dict__[name] holds it from here
        if self._name not in d:
            d[self._name] = keep if present else None


class OwnedKeptPresence(OwnedKept):
    """ShipClass._insystem_warp_transit, the in-system warp flight (Stage
    7c, spec §4.4): the row holds only its presence (`value is not None`,
    what kernel M and IsDoingInSystemWarp test), the flight object sits in
    the keep."""

    def __init__(self, key=None) -> None:
        super().__init__(int, key)

    def _present(self, h) -> bool:
        return _h.combat_get_scalar(h, self._id(),
                                    _push_code("PUSH_INT")) != 0

    def _row_write(self, h, value) -> None:
        _h.combat_set_i(h, self._id(), 0 if value is None else 1)


class OwnedKeptInstance(OwnedKept):
    """A script instance kept as itself (Stage 7c Task 3, spec §4.4;
    generalised by Stage 9+10 Task A2, spec 2026-11-19-native-app-stage9-10
    §4.2 A2; our design): the row holds its presence (`key`), its `id()`
    (`addr_key`, 0 for None; the keep holds the object, so the address is
    not reused while the row names it) and, for each method name in
    `flags`, `_method_flag` of it into the matching `flag_keys` field,
    decided from the instance's CLASS at the write (R14: an instance-level
    method is not seen); the object sits in `<name>_keep`. Declared as:

    - PreprocessingAI._preprocessing_instance (ain_pre_inst_set /
      ain_pre_inst_addr, `select_gate`): also what the SelectTarget gate's
      DamageEvent test is for its class (ain_pre_inst_damage_event,
      `_damage_event_flag`), and every write clears the walk's SelectTarget
      latch (ain_select_latched; 5c Task 4, PF10): a new instance is gated
      afresh.
    - PlainAI._script_instance (ain_script_inst_set / ain_script_inst_addr).
    - ConditionScript._instance (cond_inst_set / cond_inst_addr; Activate /
      Deactivate into cond_inst_activate / cond_inst_deactivate).

    A `focus` field (the first two) has GotFocus / LostFocus's flags for
    the node's FOCUS instance (aitree's focus_instance_of: `_script_instance`
    when not None, else `_preprocessing_instance`), so they are written
    from that instance, after the row and the keep, on every write of
    either (`_write_focus_flags`)."""

    def __init__(self, key, addr_key, flags=(), flag_keys=(),
                 select_gate=False, focus=False, init=NO_INIT) -> None:
        if len(flags) != len(flag_keys):
            raise TypeError("one flag key per flag name")
        super().__init__(int, key=key)
        self._addr_key = addr_key
        self._flags = tuple(zip(flags, flag_keys))
        self._select_gate = select_gate
        self._focus = focus
        if init is not NO_INIT and init is not None:
            raise TypeError("an OwnedKeptInstance's init is None (a row plan cannot "
                            "name a referent)")
        self._init = init

    def _init_ops(self, value) -> tuple:
        """`_row_write(h, None)` then, for a focus field, its focus flags:
        on a fresh row every focus field reads None, so every flag is
        METHOD_NONE (`_method_flag(None, ...)`)."""
        ops = [(INIT_I, self._id(), 0), (INIT_I, _fid(self._addr_key), 0)]
        if not self._focus:
            ops += [(INIT_I, _fid(key), METHOD_NONE) for _n, key in self._flags]
        if self._select_gate:
            ops += [(INIT_I, _fid("ain_pre_inst_damage_event"),
                     DAMAGE_EVENT_NONE),
                    (INIT_I, _fid("ain_select_latched"), 0)]
        if self._focus:
            ops += [(INIT_I, _fid(key), METHOD_NONE) for _n, key in self._flags]
        return tuple(ops), ()

    def _present(self, h) -> bool:
        return _h.combat_get_scalar(h, self._id(),
                                    _push_code("PUSH_INT")) != 0

    def _row_write(self, h, value) -> None:
        # Every flag first: a class whose MRO walk raises writes nothing.
        flags = () if self._focus else tuple(
            (key, _method_flag(value, name)) for name, key in self._flags)
        gate = _damage_event_flag(value) if (
            self._select_gate and value is not None) else DAMAGE_EVENT_NONE
        _h.combat_set_i(h, self._id(), 0 if value is None else 1)
        _h.combat_set_i(h, _fid(self._addr_key),
                        0 if value is None else id(value))
        for key, flag in flags:
            _h.combat_set_i(h, _fid(key), flag)
        if self._select_gate:
            _h.combat_set_i(h, _fid("ain_pre_inst_damage_event"), gate)
            _h.combat_set_i(h, _fid("ain_select_latched"), 0)

    def _write(self, obj, h, value) -> None:
        super()._write(obj, h, value)
        if self._focus:
            _write_focus_flags(obj, h, self, value)


#: The focus instance's fields, in focus_instance_of's order (aitree.cc):
#: `_script_instance` when not None, else `_preprocessing_instance`.
_FOCUS_FIELDS = ("_script_instance", "_preprocessing_instance")


def _write_focus_flags(obj, h, written, value) -> None:
    """The node's focus-instance flags (`written._flags`: (method name, row
    key) pairs, GotFocus / LostFocus) after focus field `written` took
    `value` (Stage 9+10 Task A2; our design): the focus instance from the
    node's owned focus fields in `_FOCUS_FIELDS` order, `value` standing
    for `written` and every other one read through its descriptor (only a
    node declaring both, a mod's multiple inheritance, reads one). A focus
    field the node's class does not declare as a focus OwnedKeptInstance
    is not read: the flags speak for the owned fields only."""
    inst = None
    cls = type(obj)
    for name in _FOCUS_FIELDS:
        field = _class_attr(cls, name)
        if field is written:
            inst = value
        elif type(field) is not OwnedKeptInstance or not field._focus:
            continue
        else:
            try:
                inst = field._get_slow(obj)
            except AttributeError:
                inst = None         # never set
        if inst is not None:
            break
    for name, key in written._flags:
        _h.combat_set_i(h, _fid(key), _method_flag(inst, name))


class OwnedKeptMethod(OwnedKept):
    """PreprocessingAI._preprocessing_method (Stage 7c Task 3, spec §4.4;
    our design): EVERY value is kept as itself, an exact str included (its
    identity is what aitree's method_is_current and the visit locals
    compare, so it is never read back from `_method_names`). The row holds
    whether it is set (ain_pre_method_set, new in 7c: -1 alone could not
    tell None from a value that is not an exact str), its truth
    (ain_pre_method_truth) and an exact str's id in the append-only
    method-name table (ain_pre_method_id; -1 any other value). A truth
    test that raises raises at the assignment and writes nothing."""

    def __init__(self, init=NO_INIT) -> None:
        super().__init__(int, key="ain_pre_method_set")
        if init is not NO_INIT and init is not None and type(init) is not str:
            raise TypeError("an OwnedKeptMethod's init is an exact str or "
                            "None")
        self._init = init

    def _init_ops(self, value) -> tuple:
        """`_row_write(h, value)` and the keep (the value as itself)."""
        ops = ((INIT_I, self._id(), 0 if value is None else 1),
               (INIT_I, _fid("ain_pre_method_truth"), 1 if value else 0),
               (INIT_I, _fid("ain_pre_method_id"), _method_id(value)))
        return ops, (() if value is None else ((self._keep, value),))

    def __set__(self, obj, value) -> None:
        # The truth test runs ONCE per write, at the assignment (Task 3
        # review M3): a raise writes nothing. On the main thread with a row
        # it is handed to the row write; row-less or off the main thread
        # the value is stored or queued as OwnedField's, and a queued
        # write's drain takes the truth there (_row_write).
        truth = 1 if value else 0
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None and _get_ident() == _MAIN_IDENT:
            self._row_write(h, value, truth)
            d.pop(self._name, None)
            if value is None:
                d.pop(self._keep, None)
            else:
                d[self._keep] = value
        else:
            self._store(obj, value)

    def _present(self, h) -> bool:
        return _h.combat_get_scalar(h, self._id(),
                                    _push_code("PUSH_INT")) != 0

    def _row_write(self, h, value, truth=None) -> None:
        if truth is None:
            truth = 1 if value else 0       # first: a raise writes nothing
        _h.combat_set_i(h, self._id(), 0 if value is None else 1)
        _h.combat_set_i(h, _fid("ain_pre_method_truth"), truth)
        _h.combat_set_i(h, _fid("ain_pre_method_id"), _method_id(value))


class OwnedKeptCallable(OwnedKept):
    """ConditionalAI._evaluation_function, the EvalFunc (Stage 7c Task 3,
    spec §4.4; our design): the row holds its presence (ain_eval_fn_set)
    and its `id()` (ain_eval_fn_addr, 0 for None; the keep holds the
    function, so the address is not reused while the row names it)."""

    def __init__(self, init=NO_INIT) -> None:
        super().__init__(int, key="ain_eval_fn_set")
        if init is not NO_INIT and init is not None:
            raise TypeError("an OwnedKeptCallable's init is None (a row plan cannot "
                            "name a referent)")
        self._init = init

    def _init_ops(self, value) -> tuple:
        return ((INIT_I, self._id(), 0),
                (INIT_I, _fid("ain_eval_fn_addr"), 0)), ()

    def _present(self, h) -> bool:
        return _h.combat_get_scalar(h, self._id(),
                                    _push_code("PUSH_INT")) != 0

    def _row_write(self, h, value) -> None:
        _h.combat_set_i(h, self._id(), 0 if value is None else 1)
        _h.combat_set_i(h, _fid("ain_eval_fn_addr"),
                        0 if value is None else id(value))


class OwnedAiRoot(OwnedRef):
    """ShipClass._ai, the AI tree's root (Stage 7c Task 3, spec §2 row 10;
    our design): an OwnedRef("AiNode") over the Object row's `ai_root`
    whose every write also writes `has_ai` (`0 if value is None else 1`,
    which the defensive-cloak step reads). The AI roster reads ai_root; a
    -2 root (an AI with no AiNode row) asks GetAI through the bridge (R11),
    which reads the keep. Registration's push writes both."""

    def __init__(self) -> None:
        super().__init__("AiNode", key="ai_root")
        self._has_fid = None

    def _write(self, obj, h, value) -> None:
        f = self._has_fid
        if f is None:
            f = self._has_fid = _fid("has_ai")
        super()._write(obj, h, value)   # the ref and the keep (or raises)
        _h.combat_set_i(h, f, 0 if value is None else 1)


def _edit_children_queued(obj, arg) -> None:
    field, entries = arg
    h = obj.__dict__.get("_nslot")
    if h is not None:
        field._set(obj, h, entries, False)
    else:
        obj.__dict__[field._name] = entries


class OwnedChildList(_OwnedRefKind):
    """A container node's `_ais` (PriorityListAI, SequenceAI, RandomAI),
    OWNED by the row with a VERSION (Stage 7c Task 3, spec §5; our design).

    Row: ain_ais (each member's AiNode handle in list order; -2 a member
    with no AiNode row, None included, kept in order in the side list
    `_ais_unnamed`), ain_ais_priority (a PriorityList's priorities, one per
    entry) and ain_ais_version (the list's identity: a REBIND takes a fresh
    one, an EDIT keeps it). The entries are kept alive in `_ais_keep` (a
    tuple, the value as written).

    Reads a fresh TUPLE: `((prio, node), ...)` for a PriorityList, else
    `(node, ...)` (an in-place edit then raises AttributeError, §4.5).

    Two writes (§5.2), both through `aitree_set_children`:
    - a REBIND is an assignment through the descriptor (`self._ais = ...`:
      __init__, PriorityList RemoveAI / RemoveAIByPriority, unpickling,
      registration): a fresh version, Python's "a new list object". A loop
      the walk has open on the old version has its pin take the old content
      first (the stash, aitree.cc).
    - an EDIT is `type(self)._ais.edit(self, entries)` (AddAI, Sequence
      RemoveAI / RemoveAIByIndex): the version is kept, Python's in-place
      append / sort / remove / pop.

    Accepts any iterable; a PriorityList entry must be an exact tuple of
    two whose first item is an exact int within int64 (5c's shape rule,
    which AddAI's `int(priority)` always meets). Anything else raises
    TypeError and is counted (setter_refusals). Off the main thread a write
    is queued with its value (an edit stays an edit). forget_rows hands
    back the tuple."""

    def __init__(self, priority: bool = False, init=NO_INIT) -> None:
        super().__init__("AiNode", list, "ain_ais")
        self._priority = priority
        self._prio_fid = None
        if init is not NO_INIT and tuple(init) != ():
            raise TypeError("an OwnedChildList's init is empty (a row plan "
                            "cannot name a member)")
        self._init = init

    def _init_ops(self, value) -> tuple:
        """An empty REBIND (the old `self._ais = []`): a fresh version. On
        a fresh row no loop can pin its version (0, never issued), so the
        rebind stashes nothing (aitree_set_children's stash)."""
        return ((INIT_CHILDREN, self._id(), ()),), ()

    def __set_name__(self, owner, name) -> None:
        super().__set_name__(owner, name)
        self._side = name + "_unnamed"

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        if _owned_pending and "_nslot" in obj.__dict__ \
                and _get_ident() != _MAIN_IDENT:
            obj = _queued_view(self, obj)     # read-your-writes (7b §5.4)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            try:
                return self._row_value(d, h)
            except ValueError:
                pass            # a stale handle: the dict copy, if any
        try:
            return d[self._name]
        except KeyError:
            return self._off_row(d)

    def _row_value(self, d, h) -> tuple:
        """The row's entries as a tuple (ValueError: a stale handle)."""
        ids = _h.combat_get_ids(h, self._id())
        if not ids:
            return ()
        unnamed = iter(d.get(self._side, ()))
        members = [next(unnamed, None) if t == REF_UNREPRESENTABLE
                   else _h.combat_row_object(t) for t in ids]
        if not self._priority:
            return tuple(members)
        f = self._prio_fid
        if f is None:
            f = self._prio_fid = _fid("ain_ais_priority")
        return tuple(zip(_h.combat_get_ids(h, f), members))

    def _validate(self, value):
        """The entries as a tuple, or TypeError (counted) for a value that
        is not iterable or a PriorityList entry of another shape."""
        try:
            entries = tuple(value)
            if self._priority:
                for e in entries:
                    if not (type(e) is tuple and len(e) == 2
                            and type(e[0]) is int):
                        raise TypeError(
                            "a PriorityList entry is an exact (int, node) "
                            "pair, not %r" % (e,))
                    _int64(e[0])
        except (TypeError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None
        return entries

    def _write(self, obj, h, value) -> None:
        self._set(obj, h, value, True)          # an assignment: a rebind

    def edit(self, obj, entries) -> None:
        """An in-place edit of `obj`'s list: the new entries written, the
        version kept. Validated as an assignment is."""
        value = self._validate(entries)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is None:
            d[self._name] = value
        elif _get_ident() != _MAIN_IDENT:
            _queue_owned(obj, _edit_children_queued, (self, value),
                         self._name)
        else:
            self._set(obj, h, value, False)

    def _set(self, obj, h, entries, rebind: bool) -> None:
        entries = tuple(entries)
        if self._priority:
            members = [e[1] for e in entries]
            prios = [e[0] for e in entries]
        else:
            members = list(entries)
            prios = []
        ids = [_handle_of(m, "AiNode") for m in members]
        d = obj.__dict__
        # The old keep and side list go to the binding first: a rebind of a
        # version a loop holds stashes them (aitree.cc, spec §5.4).
        _h.aitree_set_children(h, ids, prios, rebind, d.get(self._keep),
                               d.get(self._side))
        d.pop(self._name, None)
        unnamed = [m for m, t in zip(members, ids)
                   if t == REF_UNREPRESENTABLE]
        if unnamed:
            d[self._side] = unnamed
        else:
            d.pop(self._side, None)
        if entries:
            d[self._keep] = entries     # liveness; replaced last
        else:
            d.pop(self._keep, None)

    def _hand_back(self, obj, h) -> None:
        d = obj.__dict__
        if self._name not in d:
            d[self._name] = self._row_value(d, h)
        d.pop(self._side, None)
        d.pop(self._keep, None)     # __dict__[name] holds them from here


class NativeRefField(NativeField):
    """A reference to another mirrored object: pushes the referent's handle,
    -1 for None, or -2 (REF_UNREPRESENTABLE) for a referent the mirror cannot
    name: unregistered, or of another kind.
    ``lazy``: register an unregistered TGModelProperty referent on first push
    (subsystem properties are shared templates with no ``__init__`` hook).
    Every value is representable (-2), so a write is never checked."""

    _total = True

    def __init__(self, target: str, lazy: bool = False, key=None) -> None:
        super().__init__(None, key)
        self._target = target
        self._lazy = lazy

    def _ref(self, value) -> int:
        if value is None:
            return REF_NONE
        t = _slot_of(value)
        if t is None and self._lazy and _is_property(value):
            register(value, "Property")
            t = _slot_of(value)
        if t is None or (t >> _KIND_SHIFT) != _kind(self._target):
            return REF_UNREPRESENTABLE
        return t

    def _push(self, obj, h, value) -> None:
        # A stale holder or referent raises ValueError (Stage 3e; before it
        # the stale one was dropped).
        _h.combat_set_ref(h, _fid(self._key), self._ref(value))

    def _matches(self, value, mirrored) -> bool:
        return self._ref(value) == mirrored


def _handle_of(value, target: str) -> int:
    """`value`'s row handle if it is a registered row of kind `target`, else
    REF_UNREPRESENTABLE (ruling R6): the entry keeps its place."""
    t = _slot_of(value)
    if t is None or (t >> _KIND_SHIFT) != _kind(target):
        return REF_UNREPRESENTABLE
    return t


# Bumped by every write of ShipSubsystem._children (OwnedRefList._write:
# an assignment, a registration, a queued write at the drain). Our design:
# native_render_feed's glow item re-checks a controller's region classes
# when it moved since the controller's last check, because render_feed.cc
# walks an aggregate's LIVE children with the stock IsDisabled/IsDestroyed
# rule (the glow item, host_bindings.cc render_feed_glow_update).
# Monotonic for the process.
_children_gen = 0


def _goal_point(p) -> bool:
    """A TGPoint3 whose three components are floats (what kernel M reads)."""
    return (type(p) is TGPoint3 and type(p.x) is float
            and type(p.y) is float and type(p.z) is float)


class AngularSpaceField(OwnedScalar):
    """PhysicsObjectClass._angular_space, the frame a drifter's spin was set
    in: an owned int (native App layer Stage 4d Task 4; our design), so a
    native writer (the warp-state step) writes the row with no write-back.
    Its one reader, the drift step (kernel M; frozen Python copy
    oracle_motion.drift_step), tests ``getattr(obj, "_angular_space",
    DIRECTION_WORLD_SPACE) == DIRECTION_MODEL_SPACE``; the row holds the
    exact int (OwnedScalar(int): an int, a bool or an integral float within
    int64, stored as int(value); anything else raises TypeError at the
    assignment), and kernel M reads 0 as MODEL, any other as WORLD.

    It keeps the ABSENT state the old NativeOptionalField had: never written
    (or ``del``-ed), a read raises AttributeError as a plain attribute's,
    and the row holds 1 (WORLD, the reader's default) with its presence
    flag ``_angular_space_set`` 0. Any write sets the flag (mirror.cc
    set_i, so a native write is a write too); ``del`` writes 1 back, then
    clears it. forget_rows hands back the exact int, or nothing for an
    absent one. With no row it is a plain __dict__ attribute (a ``del``
    reaches only the dict)."""

    def __init__(self) -> None:
        super().__init__(int)
        self._absent = 1
        self._set_fid = None

    def _present(self, h) -> bool:
        """Row `h`'s presence flag (ValueError: a stale handle)."""
        f = self._set_fid
        if f is None:
            f = self._set_fid = (_fid("_angular_space_set"),
                                 _push_code("PUSH_INT"))
        return bool(_h.combat_get_scalar(h, f[0], f[1]))

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        if _owned_pending and "_nslot" in obj.__dict__ \
                and _get_ident() != _MAIN_IDENT:
            obj = _queued_view(self, obj)     # read-your-writes (§5.4)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            try:
                return self._read(h)
            except ValueError:
                pass            # a stale handle: the dict copy, if any
        try:
            return d[self._name]
        except KeyError:
            return self._off_row(d)

    def _read(self, h):
        """The row's int, or AttributeError while absent (ValueError:
        stale)."""
        if not self._present(h):
            raise AttributeError(self._name)
        return super()._read(h)

    def _hand_back(self, obj, h) -> None:
        try:
            super()._hand_back(obj, h)
        except AttributeError:
            pass                    # absent: it stays absent

    def __delete__(self, obj) -> None:
        d = obj.__dict__
        h = d.get("_nslot")
        if h is None:
            try:
                del d[self._name]
            except KeyError:
                raise AttributeError(self._name) from None
            return
        if _get_ident() != _MAIN_IDENT:
            _queue_owned(obj, _delete_owned_queued, self, self._name)
            return
        self._delete_row(obj, h)

    def _delete_row(self, obj, h) -> None:
        if not self._present(h):
            raise AttributeError(self._name)
        _h.combat_set_i(h, _fid(self._key), self._absent)
        _h.combat_set_i(h, self._set_fid[0], 0)


def _delete_owned_queued(obj, field) -> None:
    h = obj.__dict__.get("_nslot")
    if h is not None:
        try:
            field._delete_row(obj, h)
        except AttributeError:
            pass                    # absent at the drain: nothing to delete
    else:
        obj.__dict__.pop(field._name, None)


# ── The AI node table's encodings (native App layer Stage 5c Task 3) ───────
# Spec docs/superpowers/specs/2026-11-16-native-app-stage5c-node-table-design
# .md §1 rows 3-4, R2, R7, R11; plan P10, P14 (our design). The method-name
# table and the SelectTarget class flag the AI node's row holds. Stage 5c
# mirrored the node fields (the __dict__ the truth, each write pushed);
# since Stage 7c Task 3 the row OWNS them (OwnedKeptInstance /
# OwnedKeptMethod / OwnedKeptCallable, OwnedChildList, OwnedRefList,
# OwnedAiRoot), and 7c Task 4 deleted the mirrored kinds. The fields'
# meanings are mirror.h's Field comment.

#: `_preprocessing_method` name -> ain_pre_method_id (our design).
#: Append-only for the process: an id is never reused or dropped (reset()
#: and forget_rows() leave the table), so an id a row recorded stays equal
#: to any later push of the same name. Only an exact str is interned; the
#: table grows by one per distinct method name (a handful in the SDK).
_method_ids: dict = {}
#: The same table by id (Stage 5c Task 4: the arity cache's view reads the
#: name back). Appended with `_method_ids`, never otherwise changed.
_method_names: list = []


def _method_id(value) -> int:
    """`value`'s id in the method-name table, or -1 for a value that is
    not an exact str."""
    if type(value) is not str:
        return -1
    i = _method_ids.get(value)
    if i is None:
        i = _method_ids[value] = len(_method_ids)
        _method_names.append(value)
    return i


def _node_handle(value, target: str):
    """`value`'s row handle if it holds a row of kind `target`, else None."""
    t = _slot_of(value)
    if t is None or (t >> _KIND_SHIFT) != _kind(target):
        return None
    return t


_NO_CLASS_ATTR = object()
_OBJECT_GETATTRIBUTE = object.__dict__["__getattribute__"]


def _class_attr(cls, name):
    """`name` as the first class in `cls`'s MRO defines it (no descriptor
    is invoked, no Python runs), or _NO_CLASS_ATTR."""
    for klass in cls.__mro__:
        d = klass.__dict__
        if name in d:
            return d[name]
    return _NO_CLASS_ATTR


#: ain_pre_inst_damage_event's three values (Stage 5c Task 4, spec R14).
DAMAGE_EVENT_NONE = 0       # nothing callable: the walk reads nothing
DAMAGE_EVENT_CLASS = 1      # a class-level callable: gate, then latch
DAMAGE_EVENT_ASK = 2        # decided by Python on every visit


def _damage_event_flag(value) -> int:
    """What the SelectTarget gate's first test, `callable(getattr(inst,
    "DamageEvent", None))`, is for `value`, decided from its CLASS at the
    write (Stage 5c Tasks 3-4, spec R14; Task 3 review i1; our design):

    - DAMAGE_EVENT_ASK when the class answers attributes through code: a
      `__getattr__` anywhere in its MRO, or a `__getattribute__` that is
      not object's (the engine's `_AIScriptInstance` answers every public
      name, DamageEvent and pCodeAI included, through its catch-all
      `__getattr__`), or when its DamageEvent is a descriptor other than a
      plain function (a staticmethod, a property: what the read returns is
      the descriptor's to say). The walk then evaluates the gate as Python
      does, every visit.
    - DAMAGE_EVENT_CLASS when the class defines DamageEvent as a plain
      function, or as a callable that is not a descriptor.
    - DAMAGE_EVENT_NONE when it defines no DamageEvent, or a non-callable
      one that is not a descriptor.

    Accepted divergence (R14): an instance-level DamageEvent (in the
    instance's own __dict__) is not seen."""
    return _class_method_flag(type(value), "DamageEvent")


def _class_method_flag(cls, name) -> int:
    """`_damage_event_flag`'s rule for any method `name` of class `cls`
    (R14): ASK (2) when the class answers attributes through code or the
    attribute is a descriptor other than a plain function, CLASS (1) for a
    plain function or a non-descriptor callable, NONE (0) otherwise."""
    if (_class_attr(cls, "__getattribute__") is not _OBJECT_GETATTRIBUTE
            or _class_attr(cls, "__getattr__") is not _NO_CLASS_ATTR):
        return METHOD_ASK
    attr = _class_attr(cls, name)
    if attr is _NO_CLASS_ATTR:
        return METHOD_NONE
    if type(attr) is _FUNCTION_TYPE:
        return METHOD_CLASS
    if _class_attr(type(attr), "__get__") is not _NO_CLASS_ATTR:
        return METHOD_ASK
    return METHOD_CLASS if callable(attr) else METHOD_NONE


#: `_method_flag`'s three values (native App layer Stage 9+10 Task A2, spec
#: 2026-11-19-native-app-stage9-10 §4.2 A2; our design). The same numbers
#: as DAMAGE_EVENT_*.
METHOD_NONE = 0     # nothing callable: native code calls nothing
METHOD_CLASS = 1    # a class-level callable: native code may call it
METHOD_ASK = 2      # decided by Python every time


def _method_flag(value, name) -> int:
    """What `callable(getattr(value, name, None))` is for `value`, decided
    from its CLASS at the write (Stage 9+10 Task A2; spec §4.2 A2; our
    design): `_damage_event_flag`'s rule (`_class_method_flag`) for method
    `name`, PLUS METHOD_ASK when the class defines `__bool__` or `__len__`
    anywhere in its MRO: a caller that tests the instance by truthiness
    first (`ConditionScript.SetActive`'s `if self._instance`, spec §15 item
    12) runs Python there. None is the absent instance: METHOD_NONE.
    Accepted divergence (R14): an instance-level `name` is not seen. The
    flag does not say whether the call raises.

    TWINS (change all three together; A+B review M-3): ai_mutators.cc
    `method_flag` / `class_method_flag_c` (the same rule in C) and
    condition_edges.cc `instance_method_state` (its narrow NONE proof);
    test_stage910_method_flags.py cross-checks them."""
    if value is None:
        return METHOD_NONE
    cls = type(value)
    if (_class_attr(cls, "__bool__") is not _NO_CLASS_ATTR
            or _class_attr(cls, "__len__") is not _NO_CLASS_ATTR):
        return METHOD_ASK
    return _class_method_flag(cls, name)


_FUNCTION_TYPE = type(_damage_event_flag)


# ── The AI node table's native memos (native App layer Stage 5c Task 4) ────
# Spec R8 (our design). The EvalFunc memo and the preprocessor arity cache
# live in the node's AiNode row, which is their only copy (OWNED): the walk
# tests and writes them in C. The object an entry names (the EvalFunc, the
# preprocessing instance) is held strongly in the instance's
# `<name>_keep` slot, so the address the row records cannot be reused while
# the entry lives; a native hit is then address-equal plus key-equal, which
# is exactly the oracle's `cache[0] is fn and cache[1] == key` (and
# `cache[0] is not inst or cache[1] != method`). The attribute is a view:
# a read returns a fresh tuple or raises AttributeError (no entry); a write
# takes the whole tuple, and one whose parts the row cannot hold stores NO
# entry (the previous one is dropped too, as the dict write replaced it;
# plan P14). Both walkers read and write through the view (R16), so they
# keep the same entries.


def _exact_int64(v) -> bool:
    return type(v) is int and -_INT64_LIMIT <= v < _INT64_LIMIT


def _store_memo_queued(obj, arg) -> None:
    field, value = arg
    field._store(obj, value)


class _OwnedMemo(_OwnedAggregate):
    """What EvalMemoField and ArityCacheField share. A subclass names its
    row slots (`_set_key`, then `_slots`: ((key, how), ...), how "i" or
    "ids") and `_entry(value)`: (held object, slot values) or None for no
    entry; `_view(held, row values)` builds the read. With no row the
    value sits in __dict__ as written (an entry) or is absent (no
    entry)."""

    _total = True
    _set_key = ""
    _slots: tuple = ()

    def __init__(self) -> None:
        super().__init__(None, key=self._set_key)

    def __set_name__(self, owner, name) -> None:
        super().__set_name__(owner, name)
        self._keep = name + "_keep"

    def _validate(self, value):
        if type(value) is not tuple or len(value) != 3:
            raise _cannot_hold(self, value, "takes a 3-tuple")
        return value

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        if _owned_pending and "_nslot" in obj.__dict__ \
                and _get_ident() != _MAIN_IDENT:
            obj = _queued_view(self, obj)     # read-your-writes (§5.4)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            try:
                return self._row_value(d, h)
            except ValueError:
                pass            # a stale handle: the dict copy, if any
        try:
            return d[self._name]
        except KeyError:
            return self._off_row(d)

    def _store(self, obj, value) -> None:
        d = obj.__dict__
        h = d.get("_nslot")
        if h is None:
            if self._entry(value) is None:
                d.pop(self._name, None)
            else:
                d[self._name] = value
        elif _get_ident() != _MAIN_IDENT:
            _queue_owned(obj, _store_memo_queued, (self, value), self._name)
        else:
            self._write(obj, h, value)

    def _write(self, obj, h, value) -> None:
        entry = self._entry(value)
        d = obj.__dict__
        set_fid = _fid(self._set_key)
        if entry is None:
            _h.combat_set_i(h, set_fid, 0)
            d.pop(self._keep, None)
            return
        held, vals = entry
        for (key, how), v in zip(self._slots, vals):
            if how == "ids":
                _h.combat_set_ids(h, _fid(key), v)
            else:
                _h.combat_set_i(h, _fid(key), v)
        _h.combat_set_i(h, set_fid, 1)
        d[self._keep] = held        # the address's liveness

    def _row_value(self, d, h):
        """The view from row `h` (ValueError: stale), or AttributeError."""
        if _h.combat_get_scalar(h, _fid(self._set_key),
                                _push_code("PUSH_INT")) == 0:
            raise AttributeError(self._name)
        vals = []
        for key, how in self._slots:
            if how == "ids":
                vals.append(_h.combat_get_ids(h, _fid(key)))
            else:
                vals.append(_h.combat_get_scalar(h, _fid(key),
                                                 _push_code("PUSH_INT")))
        return self._view(d[self._keep], vals)

    def _read(self, h):
        raise TypeError("%s reads through _row_value" % self._name)

    def _hand_back(self, obj, h) -> None:
        d = obj.__dict__
        if self._name not in d:
            try:
                d[self._name] = self._row_value(d, h)
            except AttributeError:
                pass                # no entry: nothing to hand back
        d.pop(self._keep, None)

    def _release(self, obj, h) -> None:
        obj.__dict__.pop(self._name, None)


class EvalMemoField(_OwnedMemo):
    """ConditionalAI `_evalfn_cache`, `(eval_fn, key, status)` (Stage 5c
    Task 4, spec R8, plan P14): ain_memo_fn_addr `id(eval_fn)` (eval_fn
    held in `_evalfn_cache_keep`), ain_memo_key the key's ints,
    ain_memo_status the status. An entry is stored only when the key is
    an exact tuple of exact ints within int64 and the status an exact int
    within int64; a bool, a float, a str, None or a bigger int stores no
    entry (both walkers then call the EvalFunc again next time: a lost
    saving, never a wrong answer). The read returns
    `(eval_fn, key tuple, status)`."""

    _set_key = "ain_memo_set"
    _slots = (("ain_memo_fn_addr", "i"), ("ain_memo_key", "ids"),
              ("ain_memo_status", "i"))

    def _entry(self, value):
        fn, key, status = value
        if (type(key) is not tuple or not _exact_int64(status)
                or not all(_exact_int64(a) for a in key)):
            return None
        return fn, (id(fn), list(key), status)

    def _view(self, held, vals):
        return (held, tuple(vals[1]), vals[2])


class ArityCacheField(_OwnedMemo):
    """PreprocessingAI `_preprocess_arity_cache`, `(inst, method, arity)`
    (Stage 5c Task 4, spec R8): ain_arity_inst_addr `id(inst)` (inst held
    in `_preprocess_arity_cache_keep`), ain_arity_method_id the method
    name's id in the append-only table `_preprocessing_method` uses
    (`_method_id`), ain_arity the arity. A str method is interned as an
    exact str (`str.__str__`, which runs no override); an entry is stored
    only for a str method and an exact int arity within int64 (the probe
    only ever writes those: `getattr(inst, method)` refuses a non-str
    first). The read returns `(inst, method, arity)` with the interned
    exact str, which compares equal to the name it was written for."""

    _set_key = "ain_arity_set"
    _slots = (("ain_arity_inst_addr", "i"), ("ain_arity_method_id", "i"),
              ("ain_arity", "i"))

    def _entry(self, value):
        inst, method, arity = value
        if not isinstance(method, str) or not _exact_int64(arity):
            return None
        return inst, (id(inst), _method_id(str.__str__(method)), arity)

    def _view(self, held, vals):
        return (held, _method_names[vals[1]], vals[2])


class RootNodeList(_OwnedAggregate):
    """A root AI node's `_focused_preprocessors` / `_active_nodes` (Stage 5c
    Task 8, spec R10, plan P20; our design): the node handles in list order
    (`ain_focused` / `ain_active`, Ids) and a set flag, OWNED by the row,
    which the walk's root end reads and writes in C.

    Read: a fresh `list` of the members (through `aitree_object_of`); a
    list never set raises AttributeError, so `getattr(root, name, ())` is
    () as for a missing attribute. Write: any iterable of row-holding AI
    nodes (anything else raises TypeError at the assignment, nothing
    written; spec R3); the row takes their handles and the set flag, and
    `__dict__["<name>_keep"]` is replaced, at the write, by a tuple of the
    members with the root itself left out (P20: a root lists itself in
    `_active_nodes`, and that self-reference would leave its death to the
    cyclic collector). The keep holds the members strongly, as the list
    did, so a member leaves when the next write drops it. The walk
    rewrites the row and the keep (aitree.cc store_root_keep, by the same
    rule) only when the list changed, so a settled walk writes nothing.
    With no row the list sits in __dict__ as written;
    forget_rows hands it back as a list; a pickle carries the list."""

    def __init__(self, ids_key: str, set_key: str) -> None:
        super().__init__(list, key=ids_key)
        self._set_key = set_key

    def __set_name__(self, owner, name) -> None:
        super().__set_name__(owner, name)
        self._keep = name + "_keep"

    def _validate(self, value):
        try:
            values = list(value)
        except TypeError as e:
            raise _cannot_hold(self, value, e) from None
        for v in values:
            if _node_handle(v, "AiNode") is None:
                raise _cannot_hold(
                    self, v, "a member with no AiNode row (every member "
                    "must be an engine.appc.ai.ArtificialIntelligence; spec "
                    "R3)")
        return values

    def _write(self, obj, h, values) -> None:
        _h.combat_set_ids(h, _fid(self._key),
                          [_node_handle(v, "AiNode") for v in values])
        _h.combat_set_i(h, _fid(self._set_key), 1)
        obj.__dict__[self._keep] = tuple(v for v in values if v is not obj)

    def _read_view(self, h):
        if _h.combat_get_scalar(h, _fid(self._set_key),
                                _push_code("PUSH_INT")) == 0:
            raise AttributeError(self._name)
        ids = _h.combat_get_ids(h, _fid(self._key))
        try:
            return [_h.aitree_object_of(t) for t in ids]
        except ValueError as e:
            # A member's row is gone while the keep should hold it: not a
            # stale holder (whose ValueError __get__ reads as "no row").
            raise RuntimeError("%s: %s" % (self._name, e)) from None

    def _read(self, h):
        return self._read_view(h)

    def _hand_back(self, obj, h) -> None:
        d = obj.__dict__
        if self._name not in d:
            try:
                d[self._name] = self._read_view(h)
            except AttributeError:
                pass                # never set: nothing to hand back
        d.pop(self._keep, None)     # __dict__[name] holds them from here


class OwnedPresentBool(_OwnedAggregate):
    """A bool that is ABSENT until first written, the row OWNS (native App
    layer Stage 9+10 Task B4; our design): ArtificialIntelligence.
    `_done_event_fired`, which the AI roster's root end reads and sets in C
    (aitree.cc, `ain_done_fired`). The row holds the truth (`<key>`, 0 / 1)
    and a presence flag (`<set_key>`) that every write sets. Never written,
    a read raises AttributeError as a plain attribute's (so `getattr(ai,
    "_done_event_fired", False)` is False). A write takes any value with a
    truth value, stored as `bool(value)` (a raising truth test raises
    TypeError, nothing written); it reads back True or False. Off the main
    thread a write is queued with its value. With no row it is a plain
    __dict__ attribute; forget_rows hands back the bool, or nothing for an
    absent one."""

    def __init__(self, key: str, set_key: str) -> None:
        super().__init__(bool, key=key)
        self._set_key = set_key
        self._fids = None

    def _ids(self) -> tuple:
        f = self._fids
        if f is None:
            f = self._fids = (_fid(self._key), _fid(self._set_key),
                              _push_code("PUSH_INT"))
        return f

    def _validate(self, value):
        try:
            return bool(value)
        except (TypeError, ValueError) as e:
            raise _cannot_hold(self, value, e) from None

    def _write(self, obj, h, value) -> None:
        f = self._ids()
        _h.combat_set_i(h, f[0], 1 if value else 0)
        _h.combat_set_i(h, f[1], 1)

    def _read_view(self, h):
        f = self._ids()
        if not _h.combat_get_scalar(h, f[1], f[2]):
            raise AttributeError(self._name)
        return bool(_h.combat_get_scalar(h, f[0], f[2]))

    def _read(self, h):
        return self._read_view(h)

    def _hand_back(self, obj, h) -> None:
        d = obj.__dict__
        if self._name not in d:
            try:
                d[self._name] = self._read_view(h)
            except AttributeError:
                pass                # never set: it stays absent


#: `_watch_checks` of a pulse weapon whose watcher it does not own: K0 then
#: refuses the cannon (`watcher`, k0_charging.h REFUSALS), whatever it is.
WATCH_ALWAYS = -1


def _owns_watcher(weapon, watcher) -> bool:
    from engine.appc.float_range_watcher import FloatRangeWatcher
    return type(watcher) is FloatRangeWatcher \
        and watcher.__dict__.get("_owner") is weapon


def push_watch_value(weapon, value) -> None:
    """A pulse weapon's owned charge watcher committed `value` as its
    `_value` (FloatRangeWatcher._update, an adoption): into the weapon
    row's `_watch_value`, the old value of K0's WATCH entry (combat fire
    events Task 4), which OWNS the value while the row lives (Stage 3b,
    charge_watcher_row_value)."""
    h = weapon.__dict__.get("_nslot")
    if h is not None:
        if _off_main():     # the watcher's value at the drain
            _queue_push(weapon, _push_watch_value_of_arg, None,
                        "_watch_value")
            return
        _call(weapon, _h.combat_set_f, h, _fid("_watch_value"),
              float(value))


def _push_watch_value_of_arg(weapon, _arg) -> None:
    _push_watch_value_of(weapon)


def _push_watch_value_of(weapon) -> None:
    """`_watch_value` from the watcher the weapon owns now (0.0 for one it
    does not own: K0 never reads it then, it refuses the weapon). The row
    owns the value from here (_own_charge_value)."""
    watcher = weapon.__dict__.get("_charge_watcher")
    owned = _owns_watcher(weapon, watcher)
    push_watch_value(weapon, watcher._value if owned else 0.0)
    if owned:
        _own_charge_value(weapon, watcher)


# ── The pulse charge watcher's value, owned by the weapon's row (native App
# layer Stage 3b, spec 2026-11-13 §3.2; our design, as 3a's shield and
# battery watchers): once the weapon's row holds `_watch_value`, the adopted
# watcher keeps no `_value` of its own; FloatRangeWatcher._value reads and
# writes the row (float_range_watcher._WatchedValue), so K0's watcher line,
# a row write, is what Python reads. With no row or off the main thread,
# the watcher keeps its own copy.

def _charge_row(w):
    """The live row handle of the weapon whose adopted charge watcher `w`
    is, or None."""
    weapon = w._owner
    if weapon is None:
        return None
    d = weapon.__dict__
    if d.get("_charge_watcher") is not w:
        return None
    return d.get("_nslot")


def charge_watcher_row_value(w):
    """An adopted charge watcher's `_value` as its weapon's row holds it.
    AttributeError where there is none to read (not adopted, no row, a
    stale handle): what a missing `_value` is."""
    h = _charge_row(w)
    if h is None:
        raise AttributeError("_value")
    try:
        return _h.combat_get_scalar(h, _fid("_watch_value"),
                                    _push_code("PUSH_FLOAT"))
    except ValueError:
        raise AttributeError("_value") from None


def set_charge_watcher_row_value(w, value) -> bool:
    """Write an adopted charge watcher's `_value` into its weapon's row:
    True when the row took it, False when the watcher keeps it in its own
    dict (not adopted, off the main thread, no row)."""
    if _off_main():
        return False
    h = _charge_row(w)
    if h is None:
        return False
    try:
        _h.combat_set_f(h, _fid("_watch_value"), float(value))
    except (ValueError, TypeError, OverflowError):
        return False
    return True


def _own_charge_value(weapon, w) -> None:
    """The weapon's row holds the watcher's value now: the watcher's own
    copy goes. Off the main thread the push was only queued, so the row
    does not hold it yet: the watcher keeps its copy, and the drain's push
    (_push_watch_value_of) owns it then (3a's rule, our design)."""
    if _off_main():
        return
    if "_nslot" in weapon.__dict__:
        wd = getattr(w, "__dict__", None)
        if wd is not None:
            wd.pop("_value", None)


def _hand_back_charge_value(weapon) -> None:
    """The weapon's row is about to go, or its watcher to be released: the
    adopted watcher takes its value out of the row (a value already in its
    dict is the newer one and stays)."""
    w = weapon.__dict__.get("_charge_watcher")
    wd = getattr(w, "__dict__", None)
    if wd is None or "_value" in wd or wd.get("_owner") is not weapon:
        return
    try:
        wd["_value"] = charge_watcher_row_value(w)
    except AttributeError:
        pass


class ChargeWatcherField:
    """PulseWeapon._charge_watcher: keeps `_watch_checks` (what K0 reads to
    decide whether it can stand in for the watcher line) true to the watcher the
    weapon holds, when one is assigned after construction too. No __get__:
    reads are plain instance-dict reads.

    A plain FloatRangeWatcher with no owner (or this weapon) is adopted: its
    `_owner` becomes the weapon, so each check it adds or removes pushes
    the count, and each value it commits pushes `_watch_value`. Anything
    else -- a subclass (its own `_update`, which K0's logged `_value` store
    would skip), a watcher another weapon owns -- sets WATCH_ALWAYS: K0
    never stands in for it, it refuses the cannon (one naming this weapon
    as its owner is released, so its checks cannot push here). A previous
    watcher this weapon owned is released (its checks no longer push here).
    Cost: only at assignment; a weapon with no row stores the same
    values."""

    def __set_name__(self, owner, name) -> None:
        self._name = name

    def __set__(self, obj, value) -> None:
        from engine.appc.float_range_watcher import FloatRangeWatcher
        d = obj.__dict__
        old = d.get(self._name)
        if old is not None and old is not value:
            _hand_back_charge_value(obj)    # its value out of the row first
            od = getattr(old, "__dict__", None)
            if od is not None and od.get("_owner") is obj:
                del od["_owner"]        # back to the class default, None
        d[self._name] = value
        if type(value) is FloatRangeWatcher \
                and value.__dict__.get("_owner") in (None, obj):
            if value.__dict__.get("_owner") is None:
                value._owner = obj
            obj._watch_checks = len(value._checks)
            push_watch_value(obj, value._value)
            _own_charge_value(obj, value)
        else:
            # Not adopted: if it names this weapon as its owner anyway
            # (FloatRangeWatcher(owner=weapon)), release it, or its next
            # Add/RemoveRangeCheck would overwrite WATCH_ALWAYS.
            vd = getattr(value, "__dict__", None)
            if vd is not None and vd.get("_owner") is obj:
                del vd["_owner"]        # back to the class default
            obj._watch_checks = WATCH_ALWAYS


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
#: cond_watch_checks / comb_watch_checks: no watcher in the slot. Otherwise
#: the watcher's check count: a slot holds only a plain FloatRangeWatcher
#: this subsystem adopted (CondWatcherField raises for anything else, Stage
#: 3e spec §2.7).
COND_WATCH_NONE = -2
#: which (effect_queue.WATCH_*) -> (slot attribute, checks field, value
#: field).
_COND_WATCH_SLOTS = {
    _effect_queue.WATCH_CONDITION: ("_condition_watcher",
                                    "cond_watch_checks", "cond_watch_value"),
    _effect_queue.WATCH_COMBINED: ("_combined_watcher",
                                   "comb_watch_checks", "comb_watch_value"),
}


def _cond_watch_state(sub, which) -> tuple:
    """(checks, value) the row holds for `sub`'s watcher `which`: the slot
    holds None or the plain FloatRangeWatcher `sub` adopted there
    (CondWatcherField). Its value is its own copy, or the row's once the row
    owns it (FloatRangeWatcher._value). A watcher whose `_checks` or
    `_value` was replaced behind its methods (no engine code does) raises
    TypeError, as an unencodable value written past a setter does (Stage 3e
    Task 1)."""
    w = sub.__dict__.get(_COND_WATCH_SLOTS[which][0])
    if w is None:
        return COND_WATCH_NONE, 0.0
    checks = w.__dict__.get("_checks")
    value = w._value
    if type(checks) is not dict or type(value) is not float:
        raise TypeError(
            "%s: condition watcher state not representable (_checks %s, "
            "_value %s)" % (type(sub).__name__, type(checks).__name__,
                            type(value).__name__))
    return len(checks), value


def push_cond_watch(sub, which) -> None:
    """`sub`'s condition watcher `which` changed: assigned, or a check
    added or removed (FloatRangeWatcher, `_cond_owner`). Once the row holds
    an adopted watcher's value it OWNS it (native App layer Stage 3d, spec
    §3.3; our design, as 3a's shield and battery watchers): the watcher's
    own copy goes, and FloatRangeWatcher._value reads and writes the row
    (cond_watch_row_value), so the native chain's write is what Python
    reads, with no copy back."""
    h = sub.__dict__.get("_nslot")
    if h is None:
        return
    if _off_main():
        _queue_push(sub, push_cond_watch, which, "cond_watch")
        return
    n, v = _cond_watch_state(sub, which)
    slot, checks_field, value_field = _COND_WATCH_SLOTS[which]
    _call(sub, _h.combat_set_i, h, _fid(checks_field), n)
    if "_nslot" in sub.__dict__:
        _call(sub, _h.combat_set_f, h, _fid(value_field), v)
        if n >= 0 and "_nslot" in sub.__dict__:
            sub.__dict__[slot].__dict__.pop("_value", None)


def _cond_row(w):
    """(row handle, value field) of the subsystem whose adopted condition
    watcher `w` is, or None (not adopted, not in its slot, no row)."""
    sub = w._cond_owner
    if sub is None:
        return None
    slot, _checks, value_field = _COND_WATCH_SLOTS[w._cond_which]
    d = sub.__dict__
    if d.get(slot) is not w:
        return None
    h = d.get("_nslot")
    if h is None:
        return None
    return h, value_field


def cond_watch_row_value(w) -> float:
    """An adopted condition watcher's `_value` as its subsystem's row holds
    it (`cond_watch_value` / `comb_watch_value` by `_cond_which`).
    AttributeError where there is none to read (not adopted, no row, a
    stale handle): what a missing `_value` is."""
    hv = _cond_row(w)
    if hv is None:
        raise AttributeError("_value")
    try:
        return _h.combat_get_scalar(hv[0], _fid(hv[1]),
                                    _push_code("PUSH_FLOAT"))
    except ValueError:
        raise AttributeError("_value") from None


def set_cond_watch_row_value(w, value: float) -> bool:
    """Write an adopted condition watcher's `_value` into its subsystem's
    row: True when the row took it, False when the watcher keeps it in its
    own dict (not adopted, off the main thread, no row, a value float()
    refuses)."""
    if _off_main():
        return False
    hv = _cond_row(w)
    if hv is None:
        return False
    try:
        _h.combat_set_f(hv[0], _fid(hv[1]), float(value))
    except (ValueError, TypeError, OverflowError):
        return False
    return True


def _hand_back_cond_value(w) -> None:
    """Move an adopted condition watcher's value out of the row into its
    own dict, before the row goes or the watcher is released. A value
    already in the dict is the newer one and stays."""
    wd = w.__dict__
    if "_value" in wd:
        return
    try:
        wd["_value"] = cond_watch_row_value(w)
    except AttributeError:
        pass


def push_cond_watch_value(sub, which, value) -> None:
    """An owned condition watcher committed `value` (_update_queued)."""
    h = sub.__dict__.get("_nslot")
    if h is not None:
        if _off_main():     # the watcher's state at the drain
            _queue_push(sub, push_cond_watch, which, "cond_watch")
            return
        _call(sub, _h.combat_set_f, h,
              _fid(_COND_WATCH_SLOTS[which][2]), value)


class CondWatcherField:
    """ShipSubsystem._condition_watcher / _combined_watcher: a plain
    FloatRangeWatcher assigned here is ADOPTED (its `_cond_owner` is the
    subsystem, `_cond_which` the slot), so each check it adds or removes
    pushes the row, and the row owns its value once pushed (push_cond_watch;
    Stage 3d). Anything else -- not exactly a FloatRangeWatcher (an override
    of its methods would not be obeyed: the Appc contract), or another
    subsystem's or slot's adopted watcher -- raises TypeError and changes
    nothing (Stage 3e spec §2.7; our design: before it the native chain
    handed such a subsystem's writes to Python). Stock only adopts watchers
    it creates (GetConditionWatcher); the SDK has no setter. A watcher
    replaced is released, taking its value back out of the row. No
    __get__."""

    def __init__(self, which) -> None:
        self._which = which

    def __set_name__(self, owner, name) -> None:
        self._name = name

    def __set__(self, obj, value) -> None:
        from engine.appc.float_range_watcher import FloatRangeWatcher
        if value is not None:
            if type(value) is not FloatRangeWatcher:
                raise TypeError(
                    "%s.%s takes a FloatRangeWatcher or None, not %s"
                    % (type(obj).__name__, self._name, type(value).__name__))
            owner = value.__dict__.get("_cond_owner")
            if owner is not None and (
                    owner is not obj
                    or value.__dict__.get("_cond_which") != self._which):
                raise TypeError(
                    "%s.%s: the watcher is another condition watcher slot's"
                    % (type(obj).__name__, self._name))
        d = obj.__dict__
        old = d.get(self._name)
        if old is not None and old is not value:
            od = getattr(old, "__dict__", None)
            if od is not None and od.get("_cond_owner") is obj:
                _hand_back_cond_value(old)     # still in its slot here
                del od["_cond_owner"]
                del od["_cond_which"]
        d[self._name] = value
        if value is not None and value.__dict__.get("_cond_owner") is None:
            value._cond_owner = obj
            value._cond_which = self._which
        push_cond_watch(obj, self._which)


class OwnedPoseMap(_OwnedAggregate):
    """``ShipClass._articulation_poses`` ({name: (R rows, t)}) or, with
    `transitions`, ``ShipClass._articulation_transitions`` ({name: (pose0,
    state, u, duration)}): one of a ship's two articulation dicts, OWNED by
    its Object row (native App layer Stage 3c Task 13, spec 6.3; our
    design). The native articulation step (articulation_step.h) writes the
    row; nothing copies it back into Python.

    A read is a FRESH read-only mapping (types.MappingProxyType) built at the
    getter (combat_art_poses / combat_art_transitions build the dict in C++),
    so ``poses[name] = pose`` raises TypeError, as 3a's aggregates do: a
    writer writes the whole value. ABSENT until first written (AttributeError,
    so the readers' getattr(..., None) reads None), as the plain attribute
    was. A whole-value write takes any name (the SPV forces poses by name)
    and is validated at the setter, with or without a row: a value that is
    not a mapping of str names to 3x3 + 3 number poses (and, for
    transitions, a state of articulated_part.STATES and two numbers) raises
    TypeError and changes nothing; None is "absent". With no row (a row-less
    ship: an articulation refusal since Stage 3e Task 6) it is a plain
    __dict__ attribute holding the normalised dict;
    registration moves it into the row, a row about to be freed hands it
    back (hand_back_owned).
    A poses write also re-derives the ship's has_posed_parts flag and pose
    table (push_posed_parts)."""

    def __init__(self, transitions: bool = False) -> None:
        super().__init__(None)
        self._transitions = transitions

    def _validate(self, value):
        """The normalised dict ({str: pose} / {str: (pose0, state, u,
        duration)}, every number a float), or None; TypeError otherwise."""
        if value is None:
            return None
        try:
            items = list(value.items())
        except (AttributeError, TypeError):
            raise _cannot_hold(self, value, "needs a mapping") from None
        out = {}
        try:
            for name, v in items:
                if not isinstance(name, str):
                    raise TypeError("a part name that is not a str: %r"
                                    % (name,))
                if self._transitions:
                    pose0, state, u, duration = v
                    if not isinstance(state, str) or \
                            state not in _art_states():
                        raise TypeError("not an articulation state: %r"
                                        % (state,))
                    out[str(name)] = (_art_pose_norm(pose0), str(state),
                                      _art_float(u), _art_float(duration))
                else:
                    out[str(name)] = _art_pose_norm(v)
        except (TypeError, ValueError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None
        return out

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        if _owned_pending and "_nslot" in obj.__dict__ \
                and _get_ident() != _MAIN_IDENT:
            obj = _queued_view(self, obj)     # read-your-writes (§5.4)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is not None:
            try:
                v = self._read(h)
            except ValueError:
                v = d.get(self._name)   # a stale handle: the dict copy
        else:
            v = d.get(self._name)
        if v is None:
            raise AttributeError(self._name)
        return _MappingProxy(v)

    def __set__(self, obj, value) -> None:
        value = self._validate(value)
        d = obj.__dict__
        h = d.get("_nslot")
        if h is None:
            if value is None:
                d.pop(self._name, None)
            else:
                d[self._name] = value
        elif _get_ident() != _MAIN_IDENT:
            _queue_owned(obj, _push_owned_queued, (self, value), self._name)
        else:
            self._push(obj, h, value)

    def _read(self, h):
        """The row's dict (fresh, mutable), or None for an absent one
        (ValueError: a stale handle)."""
        if self._transitions:
            return _h.combat_art_transitions(h)
        return _h.combat_art_poses(h)

    def _read_view(self, h):
        v = self._read(h)
        if v is None:
            raise AttributeError(self._name)
        return _MappingProxy(v)

    def _write(self, obj, h, value) -> None:
        if self._transitions:
            _h.combat_set_art_transitions(h, None if value is None else [
                (n,) + _art_pose_flat(p0) + (st, u, dur)
                for n, (p0, st, u, dur) in value.items()])
        else:
            _h.combat_set_art_poses(h, None if value is None else [
                (n,) + _art_pose_flat(p) for n, p in value.items()])

    def _push(self, obj, h, value) -> None:
        # A validated value always encodes: a ValueError is a stale handle,
        # and raises (Stage 3e).
        self._write(obj, h, value)
        if not self._transitions:
            push_posed_parts(obj)

    _push_scalar = _push

    def _hand_back(self, obj, h) -> None:
        d = obj.__dict__
        if self._name not in d:
            v = self._read(h)
            if v is not None:
                d[self._name] = v

    def _release(self, obj, h) -> None:
        obj.__dict__.pop(self._name, None)


def _art_states() -> tuple:
    from engine.appc.articulated_part import STATES
    return STATES


def _art_float(x) -> float:
    if isinstance(x, (str, bytes)) or not isinstance(x, (int, float)):
        raise TypeError("not a number: %r" % type(x).__name__)
    return float(x)


def _art_pose_norm(pose) -> tuple:
    """A pose as part_pose stores one, every number a float: ((R rows),
    (t)). TypeError for anything that is not 3x3 + 3 numbers."""
    try:
        R, t = pose
        rows = tuple(tuple(_art_float(c) for c in row) for row in R)
        tt = tuple(_art_float(c) for c in t)
    except (TypeError, ValueError):
        raise TypeError("not a 3x3 + 3 pose: %r" % (pose,)) from None
    if len(rows) != 3 or len(tt) != 3 or any(len(r) != 3 for r in rows):
        raise TypeError("not a 3x3 + 3 pose: %r" % (pose,))
    return rows, tt


def _art_pose_flat(pose) -> tuple:
    """A normalised pose as the bindings take it: (r9 row-major, t3)."""
    R, t = pose
    return (R[0] + R[1] + R[2], t)


# Weakly keyed (review M-6): a class a test defines must not outlive it.
_owns_poses_by_type: "weakref.WeakKeyDictionary[type, bool]" = \
    weakref.WeakKeyDictionary()


def _owns_poses(cls) -> bool:
    """Whether `cls`'s articulation dicts are OwnedPoseMap (ShipClass and
    its subclasses; a test double with a plain attribute is not)."""
    v = _owns_poses_by_type.get(cls)
    if v is None:
        v = _owns_poses_by_type[cls] = isinstance(
            getattr(cls, "_articulation_poses", None), OwnedPoseMap)
    return v


def art_poses(ship):
    """`ship`'s current part poses, {name: (R, t)} (a fresh dict for a ship
    with a row), or None when it has none: what every Python reader of a
    live pose consults (articulation.pose_for_part, posed_part_names,
    time_to_reach; _posed_flag, _pose_names, _pose_table). A row's read
    goes straight to C++ (no mapping wrapper, no AttributeError for the
    common no-poses case); a row-less ship or a test double with a plain
    attribute reads its attribute."""
    d = getattr(ship, "__dict__", None)
    if d is not None:
        h = d.get("_nslot")
        if h is not None and _owns_poses(type(ship)):
            try:
                return _h.combat_art_poses(h)
            except ValueError:
                pass                # a stale handle: the attribute, if any
    return getattr(ship, "_articulation_poses", None)


def art_transitions(ship):
    """`ship`'s in-flight transitions, {name: (pose0, state, u, duration)},
    or None: as art_poses."""
    d = getattr(ship, "__dict__", None)
    if d is not None:
        h = d.get("_nslot")
        if h is not None and _owns_poses(type(ship)):
            try:
                return _h.combat_art_transitions(h)
            except ValueError:
                pass
    return getattr(ship, "_articulation_transitions", None)


#: EngageStateField's encodings: engage_kind (mirror.h).
ENGAGE_NONE, ENGAGE_HOLD, ENGAGE_TOW = 0, 1, 2
_ENGAGE_KEYS = {ENGAGE_HOLD: "hold_point", ENGAGE_TOW: "tow_offset"}


class EngageStateField(_OwnedAggregate):
    """``TractorBeamSystem._engage_state``: None, ``{"hold_point": p}`` or
    ``{"tow_offset": p}`` with p a TGPoint3 -- the geometry the tractor
    force captured (tractor_force.h). OWNED by the row (native App layer
    Stage 3b, spec 2026-11-13 §3; our design): stored as engage_kind
    (ENGAGE_*) and engage_point, and a read builds a FRESH dict and point
    from them, so the tractor force's capture and a native StopFiring's
    clear (both mirror writes) are what Python reads. Anything else raises
    TypeError at the setter, with or without a row, and changes nothing
    (Stage 3e; before it the write dropped the row)."""

    def __init__(self) -> None:
        super().__init__(None, "engage_kind")

    def _read(self, h):
        kind = _h.combat_get_scalar(h, _fid("engage_kind"),
                                    _push_code("PUSH_INT"))
        if kind == ENGAGE_NONE:
            return None
        xyz = _h.combat_get_offset(h, _fid("engage_point"))
        return {_ENGAGE_KEYS[kind]: TGPoint3(*xyz)}

    def _validate(self, value):
        try:
            self._parse(value)
        except (TypeError, ValueError, OverflowError) as e:
            raise _cannot_hold(self, value, e) from None
        return value

    def _write(self, obj, h, value) -> None:
        kind, point = self._parse(value)
        _h.combat_set_i(h, _fid("engage_kind"), kind)
        _h.combat_set_fv(h, _fid("engage_point"), list(point))

    @staticmethod
    def _parse(value):
        if value is None:
            return ENGAGE_NONE, (0.0, 0.0, 0.0)
        if type(value) is not dict or len(value) != 1:
            raise TypeError("engage state: %r" % (value,))
        for kind, key in _ENGAGE_KEYS.items():
            p = value.get(key)
            if isinstance(p, TGPoint3):
                return kind, (float(p.x), float(p.y), float(p.z))
        raise TypeError("engage state: %r" % (value,))



class OwnedMaxReady(OwnedScalar):
    """``TorpedoTube._max_ready``, OWNED by the row (Stage 7b Task 4, spec
    2026-11-18 trap §6.3; our design): an int whose setter's write also
    resizes both slot lists (`_reload_timers`, `_reload_advanced_at`) to
    the WRITTEN value, rebuilding them all loaded when the length changes
    (TorpedoTube._resize_slots(n)), so no kernel meets lists of another
    length (Stage 3b spec §4.4: K0's `slot_heal` refusal stays 0). The
    resize runs in the same main-thread block as the push (`_set_row`), so
    an off-main write's resize runs in its queued item, at the drain, with
    the value it carries: never a read of the row the drain has not
    written yet. With no row it resizes at once. During construction (no
    slot lists yet) it is a plain store. Registration's push resizes
    nothing (`_push`)."""

    def __init__(self, key=None) -> None:
        super().__init__(int, key)

    def _store(self, obj, value) -> None:
        if "_nslot" in obj.__dict__:
            super()._store(obj, value)  # the row, or queued: _set_row
            return
        self._store_rowless(obj, value)

    def _store_rowless(self, obj, value) -> None:
        # Also a queued write whose object has no row at the drain (Task 4
        # review L2): it resizes too. On the read-your-writes shadow there
        # are no slot lists, so _resize does nothing.
        obj.__dict__[self._name] = value
        self._resize(obj, value)

    def _set_row(self, obj, h, value) -> None:
        self._push_scalar(obj, h, value)
        self._resize(obj, value)

    @staticmethod
    def _resize(obj, value) -> None:
        n = max(0, int(value))
        try:
            timers = obj._reload_timers
            advanced = obj._reload_advanced_at
        except AttributeError:
            return              # constructing: no slot lists yet
        if len(timers) != n or len(advanced) != n:
            obj._resize_slots(n)


# ── Owned watchers: the generator's seven, the plant's two (phase 6 A1) ────
# The native shield and power pieces (subsystem_step.h THE SHIELD PIECE,
# THE POWER PIECE) decide each watcher's crossing themselves, so they need
# every watcher's committed `_value` and its checks. An owning subsystem
# ADOPTS each plain FloatRangeWatcher it holds (the watcher's `_watch_owner`
# is the subsystem, `_watch_index` its place: a generator's
# `_shield_watchers[i]` through ShieldWatchersField, a plant's main (0) and
# backup (1) battery watcher through PowerWatcherField), and an adopted
# watcher pushes its owner's row on every value it commits (`_update`) and
# every check it adds or removes (push_owned_watch). The owner's "ok" flag
# is 1 only when every watcher is a FloatRangeWatcher adopted by it at its
# index, with no owner of another kind; anything else is 0 and the piece is
# Python's. A script patching the watcher's methods is not honoured (spec §3
# "Mods and patches (Part A)").

_SHIELD_WATCHERS = 7
_NOT_READY = (0, [], [])


def _shield_watch_state(sub):
    """(ok, values, checks) as the mirror holds them (mirror.h
    shield_watch_*): each watcher's `_value`, and per watcher its check
    count then (threshold, direction code) per check -- 2 for FRW_BELOW,
    1 for FRW_ABOVE, 3 for anything else, in FloatRangeWatcher._crossed's
    order of tests."""
    ws = sub.__dict__.get("_shield_watchers")
    if type(ws) is not list or len(ws) != _SHIELD_WATCHERS:
        return _NOT_READY
    return _owned_watch_state(sub, ws)


def _owned_watch_state(sub, ws):
    """(ok, values, checks) of the watchers `ws` (a list, in index order)
    that `sub` owns: the shield generator's and the plant's encoding."""
    from engine.appc.float_range_watcher import FloatRangeWatcher
    below, above = FloatRangeWatcher.FRW_BELOW, FloatRangeWatcher.FRW_ABOVE
    values, checks = [], []
    for i, w in enumerate(ws):
        if type(w) is not FloatRangeWatcher:
            return _NOT_READY
        wd = w.__dict__
        if (wd.get("_watch_owner") is not sub
                or wd.get("_watch_index") != i
                or wd.get("_owner") is not None
                or wd.get("_cond_owner") is not None):
            return _NOT_READY
        try:
            v = w._value        # its own, or the owner row's
        except AttributeError:
            return _NOT_READY
        cd = wd.get("_checks")
        if type(v) is not float or type(cd) is not dict:
            return _NOT_READY
        values.append(v)
        checks.append(float(len(cd)))
        for entry in cd.values():
            if type(entry) is not tuple or len(entry) != 3:
                return _NOT_READY
            t, d = entry[0], entry[1]
            if type(t) is not float or type(d) is not int:
                return _NOT_READY
            checks.append(t)
            checks.append(2.0 if d == below else 1.0 if d == above else 3.0)
    return 1, values, checks


def push_shield_watch(sub) -> None:
    """The generator's whole watcher state (_shield_watch_state): a watcher
    adopted or released, a check added or removed."""
    h = sub.__dict__.get("_nslot")
    if h is None:
        return
    if _off_main():
        _queue_push(sub, _push_shield_watch_arg, None, "shield_watch")
        return
    ok, values, checks = _shield_watch_state(sub)
    _call(sub, _h.combat_set_i, h, _fid("shield_watch_ok"), ok)
    if ok and "_nslot" in sub.__dict__:
        _call(sub, _h.combat_set_floats, h, _fid("shield_watch_values"),
              values)
        if "_nslot" in sub.__dict__:
            _call(sub, _h.combat_set_floats, h, _fid("shield_watch_checks"),
                  checks)
            _own_watch_values(sub, sub.__dict__["_shield_watchers"])


def _push_shield_watch_arg(sub, _arg) -> None:
    push_shield_watch(sub)


def push_shield_watch_values(sub) -> None:
    """An adopted watcher committed a value (FloatRangeWatcher._update):
    the seven values. Anything unexpected takes the whole push."""
    d = sub.__dict__
    h = d.get("_nslot")
    if h is None:
        return
    if _off_main():
        _queue_push(sub, _push_shield_watch_arg, None, "shield_watch")
        return
    try:
        ws = d["_shield_watchers"]
        values = [float(w._value) for w in ws]
    except Exception:       # noqa: BLE001 -- the whole push decides
        push_shield_watch(sub)
        return
    if len(values) != _SHIELD_WATCHERS:
        push_shield_watch(sub)
        return
    _call(sub, _h.combat_set_floats, h, _fid("shield_watch_values"), values)
    _own_watch_values(sub, ws)


def _watch_values_key(owner) -> str:
    """The row field holding `owner`'s watcher values: a shield generator's
    seven or a plant's two (the same test as push_owned_watch)."""
    return ("shield_watch_values" if "_shield_watchers" in owner.__dict__
            else "power_watch_values")


def watcher_row_value(w):
    """An adopted watcher's `_value` as its owner's row holds it (the row
    owns the value once the owner's whole push succeeded: native App layer
    Stage 3a, our design). AttributeError where there is none to read (not
    adopted, no row, a stale handle, the row's list not pushed yet), which
    is what a missing `_value` is."""
    owner = w._watch_owner
    if owner is None:
        raise AttributeError("_value")
    h = owner.__dict__.get("_nslot")
    if h is None:
        raise AttributeError("_value")
    try:
        return _h.combat_get_floats(h, _fid(_watch_values_key(owner)))[
            w._watch_index]
    except (ValueError, IndexError, TypeError):
        raise AttributeError("_value") from None


def set_watcher_row_value(w, value: float) -> bool:
    """Write an adopted watcher's `_value` into its owner's row: True when
    the row took it, False when the watcher keeps it in its own dict (not
    adopted, off the main thread, no row, list not pushed)."""
    owner = w._watch_owner
    if owner is None or _off_main():
        return False
    h = owner.__dict__.get("_nslot")
    if h is None:
        return False
    try:
        _h.combat_push_float_at(h, _fid(_watch_values_key(owner)),
                                w._watch_index, value)
    except (ValueError, IndexError):
        return False
    return True


def _hand_back_value(w) -> None:
    """Move an adopted watcher's value out of the row into its own dict,
    before it leaves the row or changes index. A name already in the dict
    is the newer value and stays."""
    wd = w.__dict__
    if "_value" in wd:
        return
    try:
        wd["_value"] = watcher_row_value(w)
    except AttributeError:
        pass


def _watchers_of(owner) -> list:
    d = owner.__dict__
    ws = d.get("_shield_watchers")
    if ws is None:
        ws = [d.get(name) for name in _BATTERY_WATCHERS]
    return ws if type(ws) is list else []


def _hand_back_watchers(owner, h) -> None:
    """hand_back_owned's tail: each watcher `owner` adopted takes its value
    out of the row about to be freed (a subsystem's condition watchers and
    a pulse weapon's charge watcher too)."""
    d = owner.__dict__
    for slot, _checks, _value in _COND_WATCH_SLOTS.values():
        w = d.get(slot)
        wd = getattr(w, "__dict__", None)
        if wd is not None and wd.get("_cond_owner") is owner:
            _hand_back_cond_value(w)
    if "_charge_watcher" in owner.__dict__:
        _hand_back_charge_value(owner)
        return
    for w in _watchers_of(owner):
        wd = getattr(w, "__dict__", None)
        if wd is not None and wd.get("_watch_owner") is owner:
            _hand_back_value(w)


def _own_watch_values(owner, ws) -> None:
    """The owner's whole watcher push succeeded: the row owns each adopted
    watcher's value now, so the watcher's own copy goes."""
    if "_nslot" not in owner.__dict__:
        return
    for w in ws:
        wd = getattr(w, "__dict__", None)
        if wd is not None and wd.get("_watch_owner") is owner:
            wd.pop("_value", None)


def _adopt_one(sub, w, i) -> None:
    """`w` becomes `sub`'s watcher at index `i` unless another owner has it.
    An adopted watcher that moved takes its value out of the row first (the
    row's list is by index)."""
    from engine.appc.float_range_watcher import FloatRangeWatcher
    if type(w) is not FloatRangeWatcher:
        return
    wd = w.__dict__
    owner = wd.get("_watch_owner")
    if owner is None or owner is sub:
        if owner is sub and wd.get("_watch_index") != i:
            _hand_back_value(w)
        wd["_watch_owner"] = sub
        wd["_watch_index"] = i


def _adopt_watchers(sub, ws) -> None:
    """Each plain FloatRangeWatcher of `ws` nobody adopted: `sub`'s, at its
    index (an adopted one moved in the list takes its new index)."""
    if type(ws) is not list:
        return
    for i, w in enumerate(ws):
        _adopt_one(sub, w, i)


def _release_one(sub, w) -> None:
    wd = getattr(w, "__dict__", None)
    if wd is not None and wd.get("_watch_owner") is sub:
        _hand_back_value(w)
        del wd["_watch_owner"]
        wd.pop("_watch_index", None)


def _release_watchers(sub, old, new) -> None:
    """The watchers of the `old` list that `sub` adopted and `new` no longer
    holds: released (their value comes out of the row first)."""
    if type(old) is not list:
        return
    keep = {id(w) for w in new} if type(new) is list else set()
    for w in old:
        if id(w) not in keep:
            _release_one(sub, w)


# The plant's two (THE POWER PIECE): `_main_battery_watcher` is index 0,
# `_backup_battery_watcher` index 1, encoded as power_watch_*.
_BATTERY_WATCHERS = ("_main_battery_watcher", "_backup_battery_watcher")


def _power_watch_state(plant):
    """(ok, values, checks) of the plant's battery watchers (mirror.h
    power_watch_*), as _shield_watch_state's."""
    d = plant.__dict__
    ws = [d.get(name) for name in _BATTERY_WATCHERS]
    return _owned_watch_state(plant, ws)


def push_power_watch(plant) -> None:
    """The plant's whole battery-watcher state: a watcher adopted or
    released, a check added or removed, a value committed."""
    h = plant.__dict__.get("_nslot")
    if h is None:
        return
    if _off_main():
        _queue_push(plant, _push_power_watch_arg, None, "power_watch")
        return
    ok, values, checks = _power_watch_state(plant)
    _call(plant, _h.combat_set_i, h, _fid("power_watch_ok"), ok)
    if ok and "_nslot" in plant.__dict__:
        _call(plant, _h.combat_set_floats, h, _fid("power_watch_values"),
              values)
        if "_nslot" in plant.__dict__:
            _call(plant, _h.combat_set_floats, h, _fid("power_watch_checks"),
                  checks)
            _own_watch_values(plant, _watchers_of(plant))


def _push_power_watch_arg(plant, _arg) -> None:
    push_power_watch(plant)


def push_owned_watch(owner, values_only: bool) -> None:
    """An adopted watcher's owner (FloatRangeWatcher._watch_owner): it
    committed a value (`values_only`) or its checks changed. A shield
    generator's seven or a plant's two."""
    if "_shield_watchers" in owner.__dict__:
        if values_only:
            push_shield_watch_values(owner)
        else:
            push_shield_watch(owner)
    else:
        push_power_watch(owner)


class PowerWatcherField(NativeField):
    """``PowerSubsystem._main_battery_watcher`` (index 0) /
    ``_backup_battery_watcher`` (1): adopts the watcher (releasing the one it
    replaces) and pushes the plant's battery-watcher state."""

    def __init__(self, index: int) -> None:
        super().__init__(list, key="power_watch_ok")
        self._index = index

    def __set__(self, obj, value) -> None:
        d = obj.__dict__
        old = d.get(self._name)
        d[self._name] = value
        if old is not value:
            _release_one(obj, old)
        self._adopt(obj, value)
        push_power_watch(obj)

    def _adopt(self, obj, w) -> None:
        _adopt_one(obj, w, self._index)

    def _push(self, obj, h, value) -> None:      # _push_all
        self._adopt(obj, value)
        push_power_watch(obj)

    def audit(self, value, row) -> bool:
        return True     # _audit_power_watch, which needs the plant


def _audit_power_watch(plant, row, name) -> None:
    """The battery-watcher state as the watchers hold it NOW. Their values
    are not compared: an adopted watcher's `_value` IS the row's (owned,
    Stage 3a), so there is no second copy to disagree."""
    ok, _values, checks = _power_watch_state(plant)
    if row["power_watch_ok"] != ok:
        _failures.append((name, "power_watch_ok"))
    elif ok:
        if _hexes(checks) != _hexes(row["power_watch_checks"]):
            _failures.append((name, "power_watch_checks"))


class ShieldWatchersField(NativeField):
    """``ShieldSubsystem._shield_watchers``: adopts its watchers and pushes
    the generator's watcher state (the section comment above). An in-place
    ``_shield_watchers[i] = w`` is invisible to it; nothing writes one."""

    def __init__(self) -> None:
        super().__init__(list, key="shield_watch_ok")

    def __set__(self, obj, value) -> None:
        d = obj.__dict__
        old = d.get(self._name)
        d[self._name] = value
        _release_watchers(obj, old, value)
        _adopt_watchers(obj, value)
        push_shield_watch(obj)

    def _push(self, obj, h, value) -> None:      # _push_all
        _adopt_watchers(obj, value)
        push_shield_watch(obj)

    def audit(self, value, row) -> bool:
        return True     # _audit_shield_watch, which needs the generator


def _audit_shield_watch(sub, row, name) -> None:
    """The watcher state as the watchers hold it NOW (a check added behind
    their methods is caught, not only a missed push). Values are not
    compared: they are owned by the row (Stage 3a), as the plant's."""
    ok, _values, checks = _shield_watch_state(sub)
    if row["shield_watch_ok"] != ok:
        _failures.append((name, "shield_watch_ok"))
    elif ok:
        if _hexes(checks) != _hexes(row["shield_watch_checks"]):
            _failures.append((name, "shield_watch_checks"))


def _is_property(value) -> bool:
    from engine.appc.properties import TGModelProperty
    return isinstance(value, TGModelProperty)


def _fields_of(cls) -> tuple:
    """(attribute name, NativeField) for every mirrored attribute of cls."""
    fields = _class_fields.get(cls)
    if fields is None:
        seen, out = set(), []
        for klass in cls.__mro__:
            for name, attr in vars(klass).items():
                if name in seen:
                    continue
                seen.add(name)
                native = _native_of(attr)
                if native is not None:
                    out.append((name, native))
        fields = _class_fields[cls] = tuple(out)
    return fields


def _native_of(attr):
    return attr if isinstance(attr, NativeField) else None


def _hidden_fields(cls) -> tuple:
    """Mirrored attributes that a class in cls's MRO HIDES behind something
    that is not a Native descriptor (Torpedo's ``_containing_set`` and
    ``_radius`` properties): writes to them never reach the row. Returns
    (refs, scalars): ``refs`` is ((name, NativeRefField), ...), ``scalars``
    (name, ...) every other kind -- Torpedo's ``_containing_set`` is there
    since it became an OwnedRef (Stage 7d Task 5), which is no
    NativeRefField. Either makes ``register`` give a Torpedo no row (its own
    table mirrors it) and raise for any other class. Computed once per
    class."""
    plan = _class_hidden.get(cls)
    if plan is None:
        winner, refs, scalars = {}, [], []
        for klass in cls.__mro__:
            for name, attr in vars(klass).items():
                if name not in winner:
                    winner[name] = attr
                    continue
                native = _native_of(attr)
                if native is None or _native_of(winner[name]) is not None:
                    continue
                if name in scalars or any(n == name for n, _ in refs):
                    continue
                if isinstance(native, NativeRefField):
                    refs.append((name, native))
                else:
                    scalars.append(name)
        plan = _class_hidden[cls] = (tuple(refs), tuple(scalars))
    return plan


def _refuse_hidden(cls, refs, scalars) -> None:
    raise TypeError(
        "%s.%s hides mirrored fields %s behind its own attributes: its "
        "writes would never reach the mirror row"
        % (cls.__module__, cls.__qualname__,
           sorted([n for n, _ in refs] + list(scalars))))


# ── Row plans: one init call per AI / condition row (Stage 9+10 Task A3) ─────

class RowPlan:
    """A type's row plan (spec 2026-11-19-native-app-stage9-10 §4.2 A3; our
    design), built at its first construction by `row_plan`:

    - `kind`: "AiNode" or "Condition";
    - `flags`: the row's class facts, `_flags`' (an AiNode's `ain_kind`,
      `ain_isa` and `ain_hook`; a condition's `cond_hook`);
    - `inits`: ((name, field, value), ...) every owned field with an
      `init=`, base class first and each class's fields in declaration
      order: what the old `__init__` chain assigned (the ship ref is the
      init call's argument, not here);
    - `template`: what `_h.ai_node_init` / `_h.condition_init` copy into a
      fresh row, `(kind id, ops, keeps)`: ops `(code, field id, value)`
      (INIT_*: the flags, then an AiNode's ship ref, then each init's
      `_init_ops`), keeps `((dict key, value), ...)` set into the new
      object's `__dict__` after them.

    ORDER (our design): the template and the fallback `_init_by_assignment`
    both write `inits` in base-class-first declaration order, NOT the old
    chain's statement order (spec §4.2 A3 asked for the chain's order;
    e.g. ArtificialIntelligence's `_status` now comes before
    `_interruptable`, and every init before the constructors' plain
    attributes). Ruled by the controller 2026-11-19 (A3 review M1,
    progress.md): accepted, because the row it leaves is the same either
    way: each op writes its own field, except the focus flags, which every
    focus field's op writes with the same METHOD_NONE, and the template's
    stores are not observable to Python. A future owned field whose write
    reads another owned field (as the focus fields' do) would see a
    different neighbour value than the chain's order gave it: re-check
    this then.

    ACCEPTED DIVERGENCES from the old chain, foreign subclasses only (our
    design; no engine, SDK or local mod class subclasses the AI or
    condition classes, A3 report and review greps):
    1. a subclass defining `__setattr__` no longer sees the owned fields'
       assignments at construction (the template writes the row directly);
    2. a subclass skipping an intermediate `__init__` (calling
       `ArtificialIntelligence.__init__` straight from a PreprocessingAI
       subclass) now gets that class's init values (e.g.
       `_preprocessing_method` "") where it used to read row defaults;
    3. a subclass REDECLARING an owned field (A3 review M2): the init is
       the winning descriptor's own, not the base constructor's value. The
       old chain wrote the base's value through the subclass's descriptor;
       now a redeclaration without `init=` reads the row default (e.g.
       `_interruptable` False, not ArtificialIntelligence's True; checked
       2026-11-19), and one with its own `init=` gets that value instead
       of the base's. Observable only where the init differs from the row
       default (`_loops_remaining` does not: both 1)."""

    __slots__ = ("kind", "flags", "inits", "template")

    def __init__(self, kind, flags, inits, template) -> None:
        self.kind = kind
        self.flags = flags
        self.inits = inits
        self.template = template


_row_plans: dict = {}


def row_plan(cls, kind: str) -> RowPlan:
    """`cls`'s row plan for a row of `kind` ("AiNode" / "Condition"),
    built once and cached (cleared by `clear_row_plans`). A class that hides
    a mirrored field raises register()'s TypeError and stores no plan, so
    every construction raises, as before. The C init (ai_row_init.cc) calls
    it at a type's first construction and keeps its own copy of the
    template."""
    plan = _row_plans.get((cls, kind))
    if plan is None:
        plan = _build_row_plan(cls, kind)
        _row_plans[(cls, kind)] = plan
    return plan


def _build_row_plan(cls, kind: str) -> RowPlan:
    refs, scalars = _hidden_fields(cls)
    if refs or scalars:
        _refuse_hidden(cls, refs, scalars)
    flags = _ai_flags(cls, kind)
    winners = dict(_fields_of(cls))
    inits = []
    for klass in reversed(cls.__mro__):
        for name, attr in vars(klass).items():
            if winners.get(name) is attr and getattr(
                    attr, "_init", NO_INIT) is not NO_INIT:
                inits.append((name, attr, attr._init))
    ops = [(INIT_I, _fid(k), v) for k, v in flags.items()]
    keeps = []
    if kind == "AiNode":
        ship = winners["_ship"]
        ops.append((INIT_SHIP, ship._id(), ship._keep))
    for _name, field, value in inits:
        o, k = field._init_ops(value)
        ops.extend(o)
        keeps.extend(k)
    return RowPlan(kind, flags, tuple(inits),
                   (_kind(kind), tuple(ops), tuple(keeps)))


def clear_row_plans() -> None:
    """Drop every row plan, Python's and the C init's (each keys its class
    strongly): reset() and the per-test reset."""
    _row_plans.clear()
    if _h is not None and hasattr(_h, "ai_row_plans_clear"):
        _h.ai_row_plans_clear()


def _init_by_assignment(obj, kind: str, ship=None) -> int:
    """The row made as the old `__init__` chain made it: register(), then
    the ship ref and every init value assigned through its descriptor (in
    the chain's place, the base constructor's first statement, and in the
    plan's base-class-first declaration order, not the chain's statement
    order: RowPlan's ORDER, the same final row). The C init
    takes this path when the template cannot stand for it (our design;
    §4.2 A3's "no pre-configure fallback" keeps the deferred path): before
    configure() (register defers, the values wait in __dict__ for
    configure's push), a constructor run again on an object with a row,
    and a subclass that filled its __dict__ before its super().__init__
    (register pushes what it set first). Returns the row handle, -1 for
    none yet."""
    register(obj, kind)
    plan = row_plan(type(obj), kind)
    if kind == "AiNode":
        obj._ship = ship
    for name, _field, value in plan.inits:
        setattr(obj, name, value)
    return obj.__dict__.get("_nslot", -1)


def _ai_hook(cls) -> int:
    """ain_hook (spec §4.2 A2): 0 when the type's `_on_activated` and
    `_on_deactivated` are ArtificialIntelligence's, 1 ConditionalAI's, 2
    anything else (a class answering attributes through a
    `__getattribute__` of its own too: `_class_method_flag`'s rule)."""
    return _hook_kind(cls, ("_on_activated", "_on_deactivated"), "ai")


def _cond_hook(cls) -> int:
    """cond_hook (spec §4.2 A2): 0 when the type's `SetActive` and
    `SetInactive` are TGCondition's, 1 ConditionScript's, 2 foreign."""
    return _hook_kind(cls, ("SetActive", "SetInactive"), "cond")


def _hook_kind(cls, names, key) -> int:
    """0 / 1 when `cls`'s `names` are exactly the base's / the stock
    class's methods as `freeze_stock_hooks` took them (a stock class patched
    since reads as its own: 2), else 2. ConditionScript's (key "cond", 1)
    also needs its super() target to be TGCondition's own for both names
    (`_super_is_stock`; B1 review I-1)."""
    if _class_attr(cls, "__getattribute__") is not _OBJECT_GETATTRIBUTE:
        return 2
    if key not in _STOCK_HOOKS:
        freeze_stock_hooks()
    got = tuple(_class_attr(cls, n) for n in names)
    for k, want in enumerate(_STOCK_HOOKS[key]):
        if all(g is w for g, w in zip(got, want)):
            if key == "cond" and k == 1 and not all(
                    _super_is_stock(cls, n, base_fn) for n, base_fn in
                    zip(names, _STOCK_HOOKS["cond"][0])):
                return 2
            return k
    return 2


def _super_is_stock(cls, name, want) -> bool:
    """ConditionScript's `super().<name>()` on an instance of `cls` would
    run TGCondition's own `want`: the next class after ConditionScript in
    `cls.__mro__` defining `name` is TGCondition, defining exactly `want`
    (a patch on TGCondition, or a mixin between them, is not; B1 review
    I-1). condition_edges.cc super_is_stock is its C twin."""
    tg, cs = _STOCK_HOOKS["cond_classes"]
    mro = cls.__mro__
    if cs not in mro:
        return False
    for klass in mro[mro.index(cs) + 1:]:
        if name in klass.__dict__:
            return klass is tg and klass.__dict__[name] is want
    return False


def refresh_verdicts(obj) -> None:
    """Decide `obj`'s row verdicts again from its classes as they are NOW
    (native App layer Stage 9+10 Task B1, A3 review M5; our design). The
    walk calls this (the `refresh_verdict` op) when its native check
    (native/src/host/condition_edges.cc verdict_current) cannot confirm a
    verdict that would let it SKIP a Python call -- a method patched onto
    the class or a base since the verdict was cached -- and follows the row
    as this leaves it. An AiNode: `ain_hook`. A condition: `cond_hook`, and
    its `_instance`'s Activate / Deactivate flags. A hook verdict that
    changed also drops the row plans (Python's and the C init's), so the
    next row of that type is built with the new one. An AiNode's focus
    flags (`ain_focus_got` / `ain_focus_lost`, Stage 9+10 Task B2) are
    written again from its focus instance as it is now."""
    h = obj.__dict__.get("_nslot", -1)
    if h < 0:
        return
    cls = type(obj)
    ai_node, condition = _ai_kinds()
    k = h >> _KIND_SHIFT
    if k == ai_node:
        field, hook = "ain_hook", _ai_hook(cls)
    elif k == condition:
        field, hook = "cond_hook", _cond_hook(cls)
    else:
        return
    if hook != _h.combat_get_scalar(h, _fid(field), _push_code("PUSH_INT")):
        _h.combat_set_i(h, _fid(field), hook)
        clear_row_plans()
    if k == condition:
        descr = _class_attr(cls, "_instance")
        if isinstance(descr, OwnedKeptInstance):
            descr._row_write(h, obj._instance)
        return
    for name in _FOCUS_FIELDS:
        descr = _class_attr(cls, name)
        if type(descr) is OwnedKeptInstance and descr._focus:
            _write_focus_flags(obj, h, descr, getattr(obj, name))
            return


#: The stock hook methods a row's hook verdict names (Stage 9+10 Task B1):
#: frozen when engine.appc.ai finishes importing (`freeze_stock_hooks`), so
#: a later patch of a STOCK class's own method reads as a class of its own
#: (verdict 2: Python calls it), never as the stock body.
_STOCK_HOOKS: dict = {}


def freeze_stock_hooks() -> None:
    """Take the stock classes' hook methods as they are now, for
    `_hook_kind` and the native check (`_h.aitree_set_stock_hooks`, which
    keeps the same objects). engine.appc.ai calls it once, at the end of
    its import."""
    from engine.appc import ai
    pairs = {
        "ai": (ai.ArtificialIntelligence, ai.ConditionalAI,
               ("_on_activated", "_on_deactivated")),
        "cond": (ai.TGCondition, ai.ConditionScript,
                 ("SetActive", "SetInactive")),
    }
    for key, (base, stock, names) in pairs.items():
        _STOCK_HOOKS[key] = tuple(
            tuple(owner.__dict__[n] for n in names) for owner in (base, stock))
    _STOCK_HOOKS["cond_classes"] = (ai.TGCondition, ai.ConditionScript)
    _h.aitree_set_stock_hooks(*(f for key in ("ai", "cond")
                                for pair in _STOCK_HOOKS[key] for f in pair),
                              ai.TGCondition, ai.ConditionScript)


def _ai_flags(cls, kind: str) -> dict:
    """An AI row's class facts (`_flags`): per type, as the class is when
    its plan is built or its row registers (Stage 5c P5: a `__class__`
    reassignment later is not seen)."""
    if kind == "AiNode":
        return {"ain_kind": _h.aitree_kind_of(cls), "ain_isa": _ain_isa(cls),
                "ain_hook": _ai_hook(cls)}
    return {"cond_hook": _cond_hook(cls)}


# ── Rows ─────────────────────────────────────────────────────────────────────

def register(obj, kind: str) -> None:
    """Give `obj` a mirror row of `kind` ("Object", "Subsystem", "Property",
    "Set", "Ammo", "AiNode", "Condition"; Profile rows are owned by this
    module, one per system map). An "AiNode" / "Condition" row (Stage 5c,
    spec R1/R3: every ArtificialIntelligence and TGCondition, as the first
    statement of its constructor) takes none of the Object-only steps
    (the posed-part registration, K2's seen classes). Every row is entered
    in THE ROW OBJECT TABLE (row_object; the AI walk reads the same table,
    spec R4). The row's RowToken goes into the object's __dict__
    (ROW_TOKEN); an ObjectClass already holds one from construction (its
    transform slot, handle -1), and the row's handle is set into it.

    Live mirror: the row is made and pushed at once. Before the first
    configure() (`import App` builds two objects; a test's `_unconfigure`)
    the object gets NO row: it is recorded, weakly (`_pending_rows`), and
    configure() gives it one (_register_pending; D1, Stage 7a §2.2, our
    design). So an object has `_nslot` only while its row is pushed, and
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
    if "_nslot" in d:
        return
    cls = type(obj)
    refs, scalars = _hidden_fields(cls)
    if refs or scalars:
        if _is_torpedo_class(cls):
            return      # row-less by design: the torpedo table mirrors it
        _refuse_hidden(cls, refs, scalars)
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
    looked up; nothing pushed. Returns the handle. The row's token is set
    first, so a raise below still frees the row with the object: the
    object's existing token (ObjectClass's, made at construction; one an
    earlier, forgotten row left) takes the handle, else a new one."""
    d = obj.__dict__
    cls = type(obj)
    if kind == "Object":
        xi, xg = d.get("_xform", (-1, -1))
        h = _h.combat_register(_kind(kind), xi, xg, obj.GetObjID(), id(obj))
    else:
        h = _h.combat_register(_kind(kind))
    tok = d.get(ROW_TOKEN)
    if tok is None:
        # The token and the row object entry in one call (a failed entry
        # releases the token, which frees the row).
        d[ROW_TOKEN] = _h.combat_row_token(h, -1, -1, obj)
    else:
        tok.handle = h
        _h.combat_row_bind(h, obj)
    d["_nslot"] = h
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


def new_row_token(xform):
    """ObjectClass's token, made at construction before it has a row:
    handle -1, its transform slot `xform` (index, generation). Freed with
    the object's __dict__; registration sets the row's handle into it."""
    return _h.combat_row_token(-1, xform[0], xform[1])


# Objects registered before the first configure() (D1, Stage 7a §2.2): id ->
# (weakref to the object, its kind), in registration order. Weak: an object
# collected before configure() gets no row. Emptied once configure() has
# made and pushed every row (a failed one leaves it as it was), and by
# forget_rows (every object row-less from there).
_pending_rows: dict = {}

# The id entries (native/src/host/ai_ids.h) a pending object's constructor
# could not make with no row (A+B review M-2; our design): (the pending
# entry's weakref, map, key), in call order. _register_pending makes them
# once the rows exist; emptied with _pending_rows.
_pending_id_binds: list = []


def _defer_id_bind(obj, which: int, key) -> None:
    """ai_ids.cc's `defer`: an id entry for row-less `obj`, kept for
    configure() when `obj` waits for its deferred row (else nothing: a
    row-less object after forget_rows enters no id, as before)."""
    ent = _pending_rows.get(id(obj))
    if ent is not None and ent[0]() is obj:
        _pending_id_binds.append((ent[0], which, key))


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
    push: a reference to an object recorded later resolves). An
    ObjectClass's token (made at construction, handle -1) takes its row's
    handle: one token, never two. Then the id entries the constructors
    deferred (_pending_id_binds, A+B review M-2), in call order, as
    construction made them once configured: an AI node or condition built
    before configure() is found by GetAIByID / ConditionScript_GetByID /
    TGObject_GetTGObjectPtr from here. A failed go-live takes the rows back
    (_take_back_rows: their entries go with them) and keeps the list for
    the next. Returns [(handle, object)] for _push_pending."""
    rows = []
    for ref, kind in list(_pending_rows.values()):
        obj = ref()
        if obj is not None and "_nslot" not in obj.__dict__:
            rows.append((_register_row(obj, kind), obj))
    for ref, which, key in list(_pending_id_binds):
        obj = ref()
        if obj is not None:
            _h.ai_ids_bind_deferred(obj, which, key)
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
        if obj.__dict__.get("_nslot") == h:
            _push_all(obj, h)
    from engine.appc.ships import ShipClass
    for h, obj in rows:
        if obj.__dict__.get("_nslot") == h and isinstance(obj, ShipClass):
            push_mount_order(obj)
            if obj.__dict__.get("_nslot") == h:
                push_arriving(obj)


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
    BEFORE combat_clear(): an owned field's value is read back from its row
    first (hand_back_owned), and after the clear the row is gone. Left
    alone, each stale object's next push would raise (Stage 3e; before it
    each dropped itself one push at a time, a cascade quadratic in the
    objects earlier tests left alive). Every such object is row-less from
    here: the only way an engine object is (Stage 3e deleted _drop).
    Each keeps its row token, still naming the old handle (and an Object's
    transform slot, which still frees: the store is not cleared); the
    generations bump on clear, so that free can never meet a later row.

    The classes K2 has seen go too: with no row left, none has been seen
    (its class flags are pushed with the next row of it)."""
    # The torpedo table FIRST (Stage 7b Task 5): its owned refs
    # (`_target_ship`, `_mount_key`'s) are read back through the row object
    # table, which combat_rows_clear empties below.
    torpedo_table_clear()   # owned torpedo values handed back first
    for _handle, obj in row_objects():
        hand_back_owned(obj)        # the rows are still readable here
        obj.__dict__.pop("_nslot", None)
        obj.__dict__.pop("_native_pieces_state", None)
    # THE ROW OBJECT TABLE (every kind, the AI walk's included): no row is
    # left for it to name.
    _h.combat_rows_clear()
    _pending_rows.clear()           # row-less from here too
    _pending_id_binds.clear()
    # The Profile rows go with the clear too: no set row is left to name
    # one, and the next set push registers its system's row afresh.
    _profiles.clear()
    _profile_sets.clear()
    _h.set_index_clear_handles()    # the rosters' handles (Stage 3e Task 7)
    _discard_pending_rows()
    _forget_part_caches()
    _part_pending.clear()
    _part_leafed.clear()
    _part_polled.clear()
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
    # The hand-backs above filled the field cache for every class still
    # alive, a test's own node classes included (every AI node has a row
    # since Stage 5c), and it keys each class strongly: drop it, as reset()
    # does, so a test's class is collectable after the per-test reset (our
    # design; tests/unit/test_ai_scheduler_invariants.py pins the release).
    _class_fields.clear()
    _class_owned.clear()


# ── Deferred frees and off-main pushes (spec 2026-11-03-kernels-off-the-lock
# §2 goal 2, §4, ruling R2) ────────────────────────────────────────────────
#
# Nothing may mutate the mirror tables while a kernel computes (Task 3
# computes with the GIL released). So:
#
# - FREES are recorded, never applied where they happen: a mirror row (its
#   row token's dealloc, a replaced Profile row) and an ObjectClass's
#   transform slot (in the same token), with the row's launch module
#   (combat_unregister's k1_launch_module_release) and its part caches. A
#   pending row stays valid, so its handle is not reused, until the drain.
#   The record is NATIVE (Stage 7e Task 2; host_bindings.cc namespace
#   rowtok): a token's dealloc appends to it with no Python, on whatever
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
# the GameLoop's own end-of-tick, a paused frame (host_loop.run), the
# per-tick mirror audit (DAUNTLESS_NATIVE_AUDIT, GameLoop.tick), both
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

_get_ident = threading.get_ident
_MAIN_IDENT = threading.main_thread().ident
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
    """Record a free in the native list a dying row token records in: row
    `h` and/or transform slot `xform` (index, generation)."""
    _h.combat_defer_free(-1 if h is None else h,
                         *((-1, -1) if xform is None else xform))
    if _h.combat_pending_free_count() > PENDING_FREES_WARN:
        _warn_pending_frees()


def _warn_pending_frees(count=None) -> None:
    """More than PENDING_FREES_WARN frees recorded and none drained: one
    line. Checked where a free is recorded from Python (defer_free) and
    where a drain takes them (a token's dealloc runs no Python, so a pile of
    token frees is seen when the drain finally comes)."""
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


# ── Read-your-writes off the main thread (Stage 7b, spec 2026-11-18 §5.4;
# the controller's L1 ruling; our design) ──────────────────────────────────
# An owned field's write off the main thread is queued with its value, so the
# row does not hold it until the drain. A read on that other thread must
# still see it: a whole write built from a read (AddChildSubsystem's
# rebuild, §5.4's recipe) would otherwise drop an earlier queued write. So
# every owned read body, the C get and the C getters' owned replicas test
# ONE flag first, `_owned_pending` (mirrored to C: owned_set_pending), true
# from the first queued owned write until a drain empties the queue. Only
# when it is set, the object has a row and the thread is not the main one,
# the read runs on `_queued_view`: a row-less SHADOW of the object holding
# the row's value (the field's own `_hand_back`) with that object's queued
# writes of that field applied in order by the drain's own functions, which
# take their row-less path on it (a whole write, set_at, del, a memo
# store), over COPIES of the queued lists, dicts, sets and points: a read
# never hands out, and a replayed set_at never edits, a caller's object.
# So the read is what the same object would read row-less after
# those writes: the kind's row-less shape (a ref list a list, a scalar as
# given), never the row's normalised one. A queued write the drain would
# refuse is skipped here (the drain logs it). The main thread is never
# overlaid: it reads the row until the drain applies the queue, in recorded
# order, as before. The drain applies each entry BEFORE popping it, so a
# worker read overlapping it sees the entry in the queue or the row (every
# owned entry is an absolute write: replaying one the row holds is the
# same value). Both flags are set together (_set_owned_pending), by a
# writer after its append; the clearer re-checks the queue after clearing.
_owned_pending = False


def _set_owned_pending(on: bool) -> None:
    """The read-your-writes flag, Python's and C's, set together."""
    # ONE call writes C's flag and this module's `_owned_pending` global
    # (7b final review N1): no eval breaker lies between the two stores.
    _h.owned_set_pending(on, _MAIN_IDENT, globals())


def _queue_owned(obj, fn, arg, label) -> None:
    """_queue_push for an owned field's write (`fn` one of the four
    _queued_field knows): sets the read-your-writes flag AFTER the append,
    unconditionally (a drain clearing it in between re-checks the queue;
    an off-main write is no hot path)."""
    _queue_push(obj, fn, arg, label)
    _set_owned_pending(True)


def _clear_owned_pending() -> None:
    """Clear the flag (the drain emptied the queue), then re-check the
    queue: a write a worker appended in between sets it back."""
    _set_owned_pending(False)
    if _pending_pushes:
        _set_owned_pending(True)


def _copy_queued(value):
    """A copy of a queued value for the overlay's shadow: a list, dict, set
    or TGPoint3 is copied (a read never hands out, and a replayed set_at
    never edits, the caller's object); any other value (a referent, a
    tuple, a scalar) is itself."""
    t = type(value)
    if t is list:
        return list(value)
    if t is dict:
        return dict(value)
    if t is set:
        return set(value)
    if isinstance(value, TGPoint3):
        return TGPoint3(value.x, value.y, value.z)
    return value


class _QueuedShadow:
    """The row-less stand-in `_queued_view` reads: a copy of an object's
    instance dict without `_nslot`."""


def _queued_field(fn, arg):
    """The owned field a queued entry writes, or None (not an owned write)."""
    if fn is _push_owned_queued or fn is _set_at_queued \
            or fn is _store_memo_queued or fn is _edit_children_queued:
        return arg[0]
    if fn is _delete_owned_queued:
        return arg
    return None


def _queued_view(field, obj):
    """`obj`, or (`field` has queued writes for it) a row-less shadow
    carrying the row's value with those writes applied in order."""
    entries = None
    for ref, fn, arg, _label in tuple(_pending_pushes):  # one atomic copy
        if _queued_field(fn, arg) is field and ref() is obj:
            if entries is None:
                entries = []
            entries.append((fn, arg))
    if entries is None:
        return obj
    shadow = _QueuedShadow()
    sd = shadow.__dict__
    sd.update(obj.__dict__)
    h = sd.pop("_nslot")
    sd.pop(field._name, None)
    try:
        field._hand_back(shadow, h)     # the row's value, row-less shaped
    except (ValueError, AttributeError, TypeError):
        pass                            # stale, or absent: none to start from
    for fn, arg in entries:
        if fn is _push_owned_queued:
            arg = (arg[0], _copy_queued(arg[1]))
        elif fn is _store_memo_queued:
            arg = (arg[0], _copy_queued(arg[1]))
        try:
            fn(shadow, arg)             # its row-less path: no row write
        except Exception:               # noqa: BLE001 - the drain logs it
            pass
    # The read returns what the shadow holds, a copy no one else has; a
    # point is read through its own copy again by the kind's read.
    return shadow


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
    (push_torpedo_field's value, the torpedo table's
    append/remove) has a `replay` that reads it at the drain instead.

    The entry is held by the first argument, weakly (a collected object's
    push is skipped), or by _NO_OBJECT for a push with none. A None first
    argument is not queued: the push runs as called, so it must not write
    for None (push_arriving's None is a no-op; every other decorated push
    is never given None). A queued push that meets a stale handle at the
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


def _repush_native(obj, field) -> None:
    """A queued NativeField push: the field's value as the object holds it
    now, by the field's own push."""
    d = obj.__dict__
    h = d.get("_nslot")
    if h is None or field._name not in d:
        return
    if field._scalar is None:
        field._push(obj, h, d[field._name])
    else:
        field._push_scalar(obj, h, d[field._name])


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
        if _owned_pending:
            _clear_owned_pending()  # a flag left set on an empty queue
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
        # Applied BEFORE it leaves the queue (read-your-writes, spec §5.4):
        # a worker read overlapping this entry finds it in the queue or the
        # row. Every owned entry is an absolute write (a whole value, an
        # element at an index, a delete, a memo store), so the overlay
        # replaying one the row already holds is the same value. Only the
        # main thread pops; workers append at the right.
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
    if not pushes:
        _clear_owned_pending()


def _discard_pending_rows() -> None:
    """forget_rows: the mirror was rebuilt (combat_clear), so no pending row
    free or push may reach it. Transform-slot frees still apply: the store
    was not cleared."""
    _pending_pushes.clear()
    _clear_owned_pending()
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
    Profile row, which has no object and so no token."""
    defer_free(h)


def _obj_id_findable(obj, _findable) -> None:
    """engine.core.ids' hook: `obj` left (or rejoined) the id registry.
    Python's probe walk (SensorSubsystem.probes) skips an id that does not
    resolve; native can_detect's finds its probes by obj_id in the mirror,
    where a collected object's row waits for the drain. So the row's obj_id
    lookup follows the registry. Queued off the main thread, like a push."""
    h = obj.__dict__.get("_nslot")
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
    h = obj.__dict__.get("_nslot")
    if h is None:
        return
    _h.combat_set_obj_id_findable(
        h, _ids.get_object_by_id(obj.GetObjID()) is obj)


_ids._findable_hook = _obj_id_findable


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
    `_articulation_poses` reads IDENTITY (`pose_for_part`), so the poses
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
    ai_node, condition = _ai_kinds()
    if k == ai_node:
        # The walk's handler kind, the stock classes the type subclasses
        # (Stage 5c P5; our design) and its hook kind (Stage 9+10 A3).
        return _ai_flags(type(obj), "AiNode")
    if k == condition:
        return _ai_flags(type(obj), "Condition")
    if k == _kind("Object"):
        from engine.appc.nebula import MetaNebula
        from engine.appc.objects import DamageableObject
        from engine.appc.ships import ShipClass
        from engine.rocks.rock import RockClass
        # Class facts, by what the class IS (Stage 3e spec §3; the Appc
        # contract: no override and no patch is obeyed, and nothing here
        # calls Python). They stand in for the old implements() flags,
        # which in the engine reduced to these (the class scan,
        # tests/unit/test_stage3e_class_facts.py): GetSensorSubsystem,
        # GetCloakingSubsystem and GetShields are ShipClass's alone, and
        # IsDead is DamageableObject's.
        return {
            "is_rock": int(isinstance(obj, RockClass)),
            "is_meta_nebula": int(isinstance(obj, MetaNebula)),
            # The native nebula tracker visits a MetaNebula whose class
            # keeps the stock predicates it stands in for (R5, per type).
            "nebula_stock": _nebula_stock(type(obj)),
            # 0: the target reads dead in K1/K2/K3 (a Planet's IsDead is
            # TGObject's truthy stub in Python); the firing ship hands back.
            "is_damageable": int(isinstance(obj, DamageableObject)),
            "has_posed_parts": (_posed_flag(obj)
                                if isinstance(obj, ShipClass) else 0),
            # K2's shields_block, the sensor getters, the render feed's
            # items and the native hit all answer for a ShipClass only.
            "is_ship_class": int(isinstance(obj, ShipClass)),
            # Weapon.FireDumb's warp-in hold (K1's native dumb fire).
            "arriving": _arriving_flag(obj),
            # The native radiation driver's is_ship_warping reads the
            # ship's warp engine through a stock GetWarpEngineSubsystem
            # (R5, per type).
            "warp_lookup_stock": _warp_stock(type(obj)),
            # The native defensive-cloak controller's getters (R5, per
            # type).
            "def_ship_stock": _defensive_roles(type(obj)),
            # The native warp-state step's hold and guards (R5, per type).
            "warp_hold_stock": _warp_hold_stock(type(obj)),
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
                # The native radiation driver's IsWarping (R5, per type).
                "is_warping_stock": _warp_stock(type(obj)),
                # The roles the defensive-cloak controller may read the
                # class in (R5, per type).
                "def_sub_roles": _defensive_roles(type(obj)),
                # The native warp-state step's bodies (R5, per type).
                "warp_in_kind": _warp_in_kind(type(obj))}
    return {}


_ain_isa_by_type: dict = {}
# The stock node classes by handler kind (aitree.cc's Kind order, 1-7).
_AIN_STOCK = ("PlainAI", "PriorityListAI", "SequenceAI", "RandomAI",
              "ConditionalAI", "PreprocessingAI", "BuilderAI")


def _ain_isa(cls) -> int:
    """Bit k-1 set when `cls` subclasses the stock engine.appc.ai node
    class of handler kind k (Stage 5c P5; our design): a BuilderAI has the
    PreprocessingAI bit too. Decided once per type."""
    isa = _ain_isa_by_type.get(cls)
    if isa is None:
        from engine.appc import ai
        isa = 0
        for bit, name in enumerate(_AIN_STOCK):
            if issubclass(cls, getattr(ai, name)):
                isa |= 1 << bit
        _ain_isa_by_type[cls] = isa
    return isa


_nebula_stock_by_type: dict = {}


def _nebula_stock(cls) -> int:
    """1 for a MetaNebula class whose IsObjectInNebula and GetDamage are
    MetaNebula's own, else 0 (native App layer Stage 4d Task 1, ruling R5;
    our design): the native nebula tracker (nebula_track.h) stands in for
    the two and REFUSES a nebula of a class that overrides either (counted,
    logged once), never mis-deciding it. Decided per type, as the class is
    when its first row registers, against MetaNebula's functions as captured
    at import (nebula._STOCK_*): a patch of MetaNebula's own method is not
    stock either."""
    k = _nebula_stock_by_type.get(cls)
    if k is None:
        from engine.appc import nebula
        k = int(issubclass(cls, nebula.MetaNebula)
                and cls.IsObjectInNebula is nebula._STOCK_IS_OBJECT_IN_NEBULA
                and cls.GetDamage is nebula._STOCK_GET_DAMAGE)
        _nebula_stock_by_type[cls] = k
    return k


_warp_stock_by_type: dict = {}


def _warp_stock(cls) -> int:
    """The native radiation driver's R5 flag (native App layer Stage 4d
    Task 2, ruling R5; our design), per type, against the functions captured
    at import: for a ShipClass, 1 when its GetWarpEngineSubsystem is
    ShipClass's own (ships._STOCK_GET_WARP_ENGINE_SUBSYSTEM); for a
    WarpEngineSubsystem, 1 when its IsWarping is the stock one
    (subsystems._STOCK_IS_WARPING); 1 for any other class (the predicate
    is not asked of it: warp_state.is_ship_warping's isinstance guards).
    The step REFUSES a ship whose flag (or its warp engine's) is 0: counted,
    logged once, never mis-decided."""
    k = _warp_stock_by_type.get(cls)
    if k is None:
        from engine.appc import ships, subsystems
        if issubclass(cls, ships.ShipClass):
            k = int(cls.GetWarpEngineSubsystem
                    is ships._STOCK_GET_WARP_ENGINE_SUBSYSTEM)
        elif issubclass(cls, subsystems.WarpEngineSubsystem):
            k = int(cls.IsWarping is subsystems._STOCK_IS_WARPING)
        else:
            k = 1
        _warp_stock_by_type[cls] = k
    return k


_defensive_stock_by_type: dict = {}


def _defensive_roles(cls) -> int:
    """The native defensive-cloak controller's R5 flags (native App layer
    Stage 4d Task 3, ruling R5; our design), per type, against the
    functions captured at import (ships._STOCK_DEFENSIVE_SHIP, subsystems.
    _STOCK_DEFENSIVE_*). For a ShipClass (def_ship_stock): 1 when GetAI,
    GetTarget, GetHull, GetCloakingSubsystem and GetPowerSubsystem are the
    stock ones, else 0; 1 for any other Object class (the step reads only
    ShipClass rows). For a subsystem class (def_sub_roles): a bit per role
    whose stock methods the class keeps (defensive_cloak.h kRole*): 1 a
    CloakingSubsystem keeping IsDisabled, IsDestroyed, IsTryingToCloak,
    StartCloaking and StopCloaking; 2 any keeping GetConditionPercentage and
    GetMaxCondition (a hull); 4 a PowerSubsystem keeping
    GetBackupBatteryLimit, GetBackupBatteryPower, GetProperty and _prop_f.
    The step REFUSES a ship whose class, cloak, hull or plant lacks its
    flag: counted, logged once, never mis-decided."""
    k = _defensive_stock_by_type.get(cls)
    if k is None:
        from engine.appc import ships, subsystems

        def keeps(stock):
            return all(getattr(cls, n, None) is f for n, f in stock)
        if issubclass(cls, ships.ShipClass):
            k = int(keeps(ships._STOCK_DEFENSIVE_SHIP))
        elif issubclass(cls, subsystems.ShipSubsystem):
            k = 0
            if (issubclass(cls, subsystems.CloakingSubsystem)
                    and keeps(subsystems._STOCK_DEFENSIVE_CLOAK)):
                k |= 1
            if keeps(subsystems._STOCK_DEFENSIVE_HULL):
                k |= 2
            if (issubclass(cls, subsystems.PowerSubsystem)
                    and keeps(subsystems._STOCK_DEFENSIVE_POWER)):
                k |= 4
        else:
            k = 1
        _defensive_stock_by_type[cls] = k
    return k


_warp_in_by_type: dict = {}


def _warp_in_kind(cls) -> int:
    """The native warp-state step's R5 flag for a subsystem class (native
    App layer Stage 4d Task 5, ruling R5; our design), per type, against
    what subsystems._STOCK_WARP_IN captured at import: 0 for a class that
    is not a WarpEngineSubsystem (the step's isinstance check passes it
    over); 1 for one keeping the stock step_dewarp_drive, tick_transition,
    _hold_ship, _end_dewarp_drive, GetParentShip and _climb_to_ship (the
    same objects) and class constants (the same type and value); 2 for any
    other WarpEngineSubsystem, which the step REFUSES (counted, logged once
    naming the class), never mis-steps. Decided when the class's first row
    registers and cached until reset(): a patch made after that is not seen
    (subsystems._STOCK_WARP_IN)."""
    k = _warp_in_by_type.get(cls)
    if k is None:
        from engine.appc import subsystems
        if not issubclass(cls, subsystems.WarpEngineSubsystem):
            k = 0
        else:
            ok = all(getattr(cls, n, None) is f
                     for n, f in subsystems._STOCK_WARP_IN)
            for n, v in subsystems._STOCK_WARP_IN_CONSTANTS:
                c = getattr(cls, n, None)
                ok = ok and type(c) is type(v) and c == v
            k = 1 if ok else 2
        _warp_in_by_type[cls] = k
    return k


_warp_hold_by_type: dict = {}


def _warp_hold_stock(cls) -> int:
    """The native warp-state step's R5 flag for an Object class (Stage 4d
    Task 5, ruling R5; our design), per type: 1 for a ShipClass keeping the
    methods the slide's guards and hold stand in for (IsDead, IsDying,
    GetContainingSet, SetTranslate, SetMatrixRotation, _publish_velocity, as
    ships._STOCK_WARP_HOLD captured them at import, and SetAngularVelocity,
    PhysicsObjectClass's or RockClass's own: the same writes), else 0. A
    slide whose parent's flag is 0 is REFUSED (counted, logged once)."""
    k = _warp_hold_by_type.get(cls)
    if k is None:
        from engine.appc import ships
        from engine.rocks import rock
        k = 0
        if issubclass(cls, ships.ShipClass):
            sav = getattr(cls, "SetAngularVelocity", None)
            k = int(all(getattr(cls, n, None) is f
                        for n, f in ships._STOCK_WARP_HOLD)
                    and (sav is ships._STOCK_SET_ANGULAR_VELOCITY
                         or sav is rock._STOCK_ROCK_SET_ANGULAR_VELOCITY))
        _warp_hold_by_type[cls] = k
    return k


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
    its poses (OwnedPoseMap: the SPV's force_*),
    SetupProperties just gave it a script, or a part was severed / the
    severed parts were forgotten (part_severance: the table's detached
    bits, synchronously -- MAP R6). The native articulation step derives
    both itself for the poses it moves (Stage 3c Task 12), so this serves
    only those Python writes. The flag reads only the current poses (never
    the rig)."""
    h = ship.__dict__.get("_nslot")
    if h is not None:
        flag = _posed_flag(ship)
        _call(ship, _h.combat_set_i, h, _fid("has_posed_parts"), flag)
        if "_nslot" in ship.__dict__:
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
# (PartLeafField), and a push in another order moves _part_gen. Hull
# pieces index these names (hull_bounds.push_native_pieces). ⚠️ The
# mirror's order can still LAG posed_part_names: a rig snapshot, restore
# or reset bumps the generation without a push, and a class shadowing
# PartLeafField is only polled. Until the next resolve_part_slots pushes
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
#     becomes known on a registered row -- the PartLeafField on ObjectClass,
#     or for a class shadowing it, the row polled (_part_polled);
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
_part_polled: "weakref.WeakValueDictionary[int, object]" = \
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
        _part_polled.pop(h, None)


def _part_mark(obj) -> None:
    """`obj`'s row may have stale slots it can now resolve: its leaf became
    known (PartLeafField), or it registered with one (THE PENDING SET)."""
    global _part_epoch
    h = obj.__dict__.get("_nslot")
    if h is not None and _leaf_known(obj) is not None:
        _part_leafed[h] = obj
        _part_pending[h] = None
        _part_epoch += 1


def _part_registered(obj, h) -> None:
    """register: a new Object row. Pending if its leaf is known already;
    polled if its class shadows the leaf descriptor (a write to the leaf
    would not be seen)."""
    if not isinstance(getattr(type(obj), "_articulation_leaf", None),
                      PartLeafField):
        _part_polled[h] = obj
    _part_mark(obj)


def _part_poll() -> None:
    """Rows whose class shadows PartLeafField: one whose leaf is known now
    is pending (and polled no longer: a known leaf only changes what a
    resolution finds, never whether the slots are stale)."""
    global _part_epoch
    for h, obj in list(_part_polled.items()):
        if obj.__dict__.get("_nslot") != h:
            _part_polled.pop(h, None)
        elif _leaf_known(obj) is not None:
            _part_polled.pop(h, None)
            _part_leafed[h] = obj
            _part_pending[h] = None
            _part_epoch += 1


def _part_prune() -> None:
    """After a sweep at a generation not swept before: "every leafed handle
    is pending" becomes explicit -- the ones still stale, by state, join the
    pending set (whose own members stay: each leaves only as THE PENDING
    SET says)."""
    global _part_swept, _part_epoch
    gen = _part_gen
    resolved = _resolved_gen
    for h, obj in list(_part_leafed.items()):
        if (obj.__dict__.get("_nslot") == h and resolved.get(h) != gen
                and _leaf_known(obj) is not None):
            _part_pending[h] = None
    _part_swept = gen
    _part_epoch += 1


class PartLeafField:
    """``ObjectClass._articulation_leaf`` (ShipClass sets it; None until
    articulation.leaf_for caches it): a write marks the row pending for the
    part-slot resolution (THE PENDING SET), since a ship whose leaf was
    unknown was never resolved. ABSENT until first written (the readers use
    getattr(..., None) and the instance dict)."""

    def __set_name__(self, owner, name) -> None:
        self._name = name

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        try:
            return obj.__dict__[self._name]
        except KeyError:
            raise AttributeError(self._name) from None

    def __set__(self, obj, value) -> None:
        obj.__dict__[self._name] = value
        _part_mark(obj)
        _leaf_learned(obj)
        push_art_leaf(obj)

    def __delete__(self, obj) -> None:
        try:
            del obj.__dict__[self._name]
        except KeyError:
            raise AttributeError(self._name) from None


def _leaf_learned(obj) -> None:
    """A registered ship's leaf became known: re-push its pose table now.
    Before the leaf it went in sorted(poses) order (_pose_names); from now
    on it must be in posed_part_names order, which the hull pieces (synced
    by the same push) and an emitter registration index at once. Waiting
    for the next step boundary's resolve_part_slots left a window in which
    a collision read the wrong part's pose (our design)."""
    if _leaf_known(obj) is None:
        return
    h = obj.__dict__.get("_nslot")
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
    h = obj.__dict__.get("_nslot")
    if h is not None:
        # A leaf may be learned mid-walk; an unencodable table stays as last
        # pushed (the slots stay stale, the kernels' fallback).
        _push_pose_table(obj, h, _posed_flag(obj))


def _leaf_known(ship):
    """The ship's hardpoint leaf if `articulation.leaf_for` already cached a
    non-empty one, else None. Never resolves it (MAP R5: on a ship whose
    script is not set yet, leaf_for would cache "" for good)."""
    leaf = ship.__dict__.get("_articulation_leaf")
    return leaf if isinstance(leaf, str) and leaf else None


def _pose_names(ship) -> tuple:
    """`articulation.posed_part_names(ship)` once the leaf is cached (it
    then never resolves it). Before that, the names the pose dict holds,
    sorted -- what posed_part_names gives for a rig-less leaf; no slot can
    have been resolved against them (resolution needs the leaf)."""
    if isinstance(ship.__dict__.get("_articulation_leaf"), str):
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
    if "_nslot" in ship.__dict__:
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
        # A subsystem's `_children` through its descriptor: owned (Stage
        # 7b), it is not in the instance dict while the row lives. Anything
        # else (a test's stand-in) by its dict, as before.
        if isinstance(sub, _ship_subsystem_class()):
            children = getattr(sub, "_children", None)    # never set: none
        else:
            children = sub.__dict__.get("_children") if hasattr(
                sub, "__dict__") else None
        if children:
            stack.extend(reversed(list(children)))
    return out


def _part_slot(leaf, names, sub):
    """The index in `names` of the part `articulation._live_part` resolves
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
    h = ship.__dict__.get("_nslot")
    leaf = _leaf_known(ship)
    if h is None or leaf is None:
        if h is not None:       # nothing to do until a leaf is written
            _part_pending.pop(h, None)
        return
    from engine.appc import articulation
    names = articulation.posed_part_names(ship)
    if not _push_pose_table(ship, h, _posed_flag(ship), names):
        return
    if ship.__dict__.get("_nslot") != h:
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
    if _part_polled:
        _part_poll()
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
            h = ship.__dict__.get("_nslot")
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
    h = ship.__dict__.get("_nslot")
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
    h = bank.__dict__.get("_nslot")
    if h is None:
        return
    ok, speed, life = _pulse_params(bank)
    # Set before module_ok, the state that lets the kernel launch.
    from engine.appc import weapon_subsystems as ws
    _h.combat_set_launch_module(
        h, ws.pulse_module(ws.pulse_module_script(bank)) if ok else None)
    _call(bank, _h.combat_set_i, h, _fid("module_ok"), ok)
    if "_nslot" in bank.__dict__:
        _call(bank, _h.combat_set_f, h, _fid("launch_speed"), speed)
    if "_nslot" in bank.__dict__:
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


@_main_or_queue("_push_ammo_row")
def _push_ammo_row(ammo) -> None:
    """Push the ammo type's launch as cached now, resolving nothing."""
    h = ammo.__dict__.get("_nslot")
    if h is None:
        return
    state, speed = _ammo_launch(ammo)
    # The module a kernel SPAWN of this type carries (its fire-time
    # module), set before the state that lets the kernel launch.
    _h.combat_set_launch_module(h, _ammo_module(ammo, state))
    _call(ammo, _h.combat_set_i, h, _fid("ammo_launch_state"), state)
    if "_nslot" in ammo.__dict__:
        _call(ammo, _h.combat_set_f, h, _fid("ammo_launch_speed"),
              float(speed))


def _slot0_launch(prop) -> tuple:
    """(slot0_launch_state, slot0_launch_speed, module) of a torpedo system
    property: its slot-0 script's cached launch -- the script
    the kernel launches for a tube with no ammo type
    (`parent.GetProperty().GetTorpedoScript(0)`; fire control native only,
    M8.2) -- unresolved when it has none (the launch does not fire).
    Read from the instance dict, so it is safe while the property is still
    being built."""
    from engine.appc import weapon_subsystems as ws
    scripts = prop.__dict__.get("_torpedo_scripts")
    script = scripts.get(0) if isinstance(scripts, dict) else None
    if not script:
        return (ws.LAUNCH_UNRESOLVED, 0.0, None)
    state, speed = ws._tube_launch_cache.get(script,
                                             (ws.LAUNCH_UNCACHED, 0.0))
    mod = (ws._projectile_modules.get(script)
           if state == ws.LAUNCH_CACHED else None)
    return (state, speed, mod)


@_main_or_queue("push_slot0_launch")
def push_slot0_launch(prop) -> None:
    """Push a torpedo system property's slot-0 launch (_slot0_launch), its
    script's launch cached first (_cache_tube_launch, as an ammo type's):
    at its row's creation, its SetTorpedoScript, a cache re-read."""
    scripts = prop.__dict__.get("_torpedo_scripts")
    if isinstance(scripts, dict):
        _cache_tube_launch(scripts.get(0))
    _push_slot0_row(prop)


@_main_or_queue("_push_slot0_row")
def _push_slot0_row(prop) -> None:
    """Push the property's slot-0 launch as cached now, resolving nothing."""
    h = prop.__dict__.get("_nslot")
    if h is None or "_torpedo_scripts" not in prop.__dict__:
        return
    state, speed, mod = _slot0_launch(prop)
    # The module a kernel SPAWN of this launch carries, set before the
    # state that lets the kernel launch.
    _h.combat_set_launch_module(h, mod)
    _call(prop, _h.combat_set_i, h, _fid("slot0_launch_state"), state)
    if "_nslot" in prop.__dict__:
        _call(prop, _h.combat_set_f, h, _fid("slot0_launch_speed"),
              float(speed))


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
        if (obj.__dict__.get("_nslot") == h
                and (h >> _KIND_SHIFT) == _kind("Subsystem")
                and _weapon_kind(obj) == 6
                and ws.pulse_module_script(obj) in stale):
            push_pulse_params(obj)


def _arriving_flag(ship) -> int:
    """warp_state.is_arriving(ship) (Weapon.FireDumb's warp-in hold), read
    from the instance dicts: safe while the ship is still being built."""
    from engine.appc.ships import ShipClass
    from engine.appc.subsystems import WarpEngineSubsystem
    if not isinstance(ship, ShipClass):
        return 0
    # Read through the slot's descriptor (Stage 7b: an OwnedMountRef reads
    # its row; a mirrored one its dict, a never-set one the descriptor,
    # which is no WarpEngineSubsystem). The slide is owned by the sub's row
    # (Stage 4d Task 5): read through its descriptor too.
    sub = getattr(ship, "_warp_engine_subsystem", None)
    return int(isinstance(sub, WarpEngineSubsystem)
               and getattr(sub, "_dewarp_drive", None) is not None)


@_main_or_queue("push_arriving")
def push_arriving(ship) -> None:
    """The ship's warp-in slide began or ended
    (WarpEngineSubsystem._begin_dewarp_drive / _end_dewarp_drive)."""
    if ship is not None:
        h = ship.__dict__.get("_nslot")
        if h is not None and (h >> _KIND_SHIFT) == _kind("Object"):
            _call(ship, _h.combat_set_i, h, _fid("arriving"),
                  _arriving_flag(ship))


def refresh_stale_pulse_params() -> None:
    global _pulse_stale
    if _pulse_stale:
        _pulse_stale = False
        refresh_pulse_params()


def refresh_pulse_params() -> None:
    """Every pulse bank, ammo type and torpedo property already built
    re-reads its module."""
    for h, obj in row_objects():
        if obj.__dict__.get("_nslot") != h:
            continue
        k = h >> _KIND_SHIFT
        if k == _kind("Subsystem") and _weapon_kind(obj) == 6:
            push_pulse_params(obj)
        elif k == _kind("Ammo"):
            push_ammo_launch(obj)
        elif k == _kind("Property"):
            push_slot0_launch(obj)


#: The PowerProperty values PowerSubsystem._prop_f reads every tick (its
#: getter names less "Get"), mirrored on every Property row (mirror.h).
POWER_PROPERTY_FIELDS = ("PowerOutput", "MainBatteryLimit",
                         "BackupBatteryLimit", "MainConduitCapacity",
                         "BackupConduitCapacity")
#: The RepairSubsystemProperty values RepairSubsystem reads every tick
#: (GetMaxRepairPoints, GetNumRepairTeams), mirrored on every Property row.
REPAIR_PROPERTY_FIELDS = ("MaxRepairPoints", "NumRepairTeams")
#: Every data-bag field a Property row mirrors: their setters push
#: (properties.TGModelProperty.__getattr__).
MIRRORED_PROPERTY_FIELDS = frozenset(("MaxCondition",)
                                     + POWER_PROPERTY_FIELDS
                                     + REPAIR_PROPERTY_FIELDS)

_INT64_MAX = (1 << 63) - 1


def _repair_property_values(prop) -> dict:
    """The two values as RepairSubsystem's getters read them --
    ``float(v)`` / ``int(v)`` of the data-bag value, 0.0 / 0 for None --
    and repair_props_ok: 1 only when both are read that way (no class
    getter of the name) and convert without raising (an int that fits the
    row)."""
    cls = type(prop)
    ok = 1
    for name in REPAIR_PROPERTY_FIELDS:
        if getattr(cls, "Get" + name, None) is not None:
            ok = 0
    points, teams = 0.0, 0
    try:
        v = prop._data.get(("MaxRepairPoints", ()), None)
        if v is not None:
            points = float(v)
        v = prop._data.get(("NumRepairTeams", ()), None)
        if v is not None:
            teams = int(v)
        if not -_INT64_MAX <= teams <= _INT64_MAX:
            raise OverflowError(teams)
    except (TypeError, ValueError, OverflowError):
        ok, points, teams = 0, 0.0, 0
    return {"MaxRepairPoints": points, "NumRepairTeams": teams,
            "repair_props_ok": ok}


def _power_property_values(prop) -> dict:
    """The five values as _prop_f reads them, `float(value or 0.0)` from the
    data bag, and power_props_ok: 1 only when every one is read that way
    (no class getter of its name: _prop_f's own probe) and is a float."""
    vals = {}
    cls = type(prop)
    ok = 1
    for name in POWER_PROPERTY_FIELDS:
        v = 0.0
        if getattr(cls, "Get" + name, None) is not None:
            ok = 0
        else:
            try:
                v = float(prop._data.get((name, ()), None) or 0.0)
            except (TypeError, ValueError, OverflowError):
                ok = 0
                v = 0.0
        vals[name] = v
    vals["power_props_ok"] = ok
    return vals


_UNHELD = (TypeError, ValueError, OverflowError)


def _chain_values(d) -> tuple:
    """(chains, chains_ok): each chain's group ids, int() of each and in
    int64 range; ([], 0) when any does not convert (Stage 3e, our design:
    the row keeps no partial chain)."""
    try:
        chains = []
        for _label, groups in d.get("_firing_chains") or ():
            ids = [int(g) for g in groups]
            for g in ids:
                _int64(g)
            chains.append(ids)
        return chains, 1
    except _UNHELD:
        return [], 0


def _property_values(prop) -> dict:
    """Every value a Property row mirrors, read from the object, and the
    rows' ok flags. Never raises (Stage 3e spec §2.4; our design): a
    hardpoint value the row cannot hold -- a mod script may set any -- is
    stored neutral with its flag 0 (MaxCondition_ok, groups_ok, chains_ok,
    power_props_ok, repair_props_ok), and every native reader of it
    refuses, counted. Stock hardpoints are numeric: every flag is 1."""
    pm = prop._data.get(("MaxCondition", ()))
    d = prop.__dict__
    # Only a WeaponSystemProperty carries chains (WeaponSystem.GetFiringChains
    # reads [] from any other); every WeaponProperty may carry Groups.
    chains, chains_ok = _chain_values(d)
    try:
        groups = int(d.get("_groups", 0))
        _int64(groups)
        groups_ok = 1
    except _UNHELD:
        groups, groups_ok = 0, 0
    vals = {"_firing_chains": chains, "chains_ok": chains_ok,
            "_groups": groups, "groups_ok": groups_ok}
    if pm is None:
        vals.update(MaxCondition_set=0, MaxCondition=0.0, MaxCondition_ok=1)
    else:
        try:
            vals.update(MaxCondition_set=1, MaxCondition=float(pm),
                        MaxCondition_ok=1)
        except _UNHELD:
            vals.update(MaxCondition_set=0, MaxCondition=0.0,
                        MaxCondition_ok=0)
    vals.update(_power_property_values(prop))
    vals.update(_repair_property_values(prop))
    return vals


def _push_extras(obj, h) -> None:
    flags = _flags(obj, h)
    for name, v in flags.items():
        _call(obj, _h.combat_set_i, h, _fid(name), v)
    k = h >> _KIND_SHIFT
    ai_node, condition = _ai_kinds()
    if k == ai_node or k == condition:
        return      # an AI row has no extras past its flags
    if k == _kind("Object"):
        if flags.get("is_ship_class") and "_nslot" in obj.__dict__:
            _push_pose_table(obj, h, flags["has_posed_parts"])
        # Articulation's inputs (Stage 3c Task 11): the leaf, the severed
        # parts, and the player handle when this row is the player's.
        push_art_leaf(obj)
        push_art_detached(obj)
        # The pose state is owned (OwnedPoseMap): _push_all moves a value
        # set before the row into it with the other owned fields.
        if obj is _current_player() and "_nslot" in obj.__dict__:
            push_player()
    elif k == _kind("Property"):
        push_property(obj)
        if "_nslot" in obj.__dict__:
            push_slot0_launch(obj)
    elif k == _kind("Subsystem"):
        # A pulse cannon's module params are pushed by _push_all AFTER the
        # fields (Stage 7b Task 2): the module is named by `_property`,
        # row-owned, which reads its row's None until its own push.
        if "_nslot" in obj.__dict__ and _weapon_kind(obj) == 6:
            _push_watch_value_of(obj)
        for which in _COND_WATCH_SLOTS:
            if "_nslot" in obj.__dict__:
                push_cond_watch(obj, which)
    elif k == _kind("Set"):
        push_set_members(obj)
        push_set_frame(obj)
    elif k == _kind("Ammo"):
        push_ammo_launch(obj)


def _push_all(obj, h, owned: bool = True) -> None:
    """Every mirrored field of `obj` into row `h`. `owned=False` (a
    re-push of a row that lives on: native_subsystems' after a raise) leaves
    the owned fields alone: the row is their only copy (Stage 3a)."""
    _push_extras(obj, h)
    d = obj.__dict__
    for name, field in _fields_of(type(obj)):
        if not owned and isinstance(field, OwnedField):
            continue
        if name in d:
            field._push(obj, h, d[name])
        elif isinstance(field, OwnedClassDefault):
            field._push(obj, h, field._absent)  # the absent value
    if "_nslot" in d:
        for name, field in _owned_fields_of(type(obj)):
            field._release(obj, h)  # the row owns it now
    # A pulse cannon's projectile module, read through its `_property`
    # (row-owned since Stage 7b Task 2: the row holds it only from its own
    # push above, so this runs after the fields, never in _push_extras).
    # An AI row is decided by its own kind first: it looks up no other kind
    # (Stage 5c, spec §3.2 item 3; test_ai_tree_construction_calls).
    if ("_nslot" in d and (h >> _KIND_SHIFT) not in _ai_kinds()
            and (h >> _KIND_SHIFT) == _kind("Subsystem")
            and _weapon_kind(obj) == 6):
        push_pulse_params(obj)


@_main_or_queue("reclassify")
def reclassify(ship) -> None:
    """`ship.__class__` changed (engine.rocks.rock): re-push its class flags,
    and re-file it in the set index's class buckets."""
    from engine.appc import set_index
    set_index.on_reclassified(ship)
    proximity_cache.bump()
    cls = type(ship)
    if cls not in _k2_seen_set:
        _k2_seen_set.add(cls)
        _k2_seen.append(cls)
    h = ship.__dict__.get("_nslot")
    if h is not None:
        _push_extras(ship, h)


@_main_or_queue("push_field")
def push_field(obj, name: str) -> None:
    """A mirrored attribute was mutated IN PLACE (the AI nodes' `_ais`
    and `_conditions` lists, engine.appc.ai): re-push its current value
    through its descriptor. An owned field is no mirrored attribute (its
    row is the only copy): it is skipped."""
    _repush_field(obj, name)


@_main_or_queue("push_property")
def push_property(prop) -> None:
    """A property value the mirror holds was written: a data-bag entry of
    MIRRORED_PROPERTY_FIELDS (MaxCondition, the five power values, the two
    repair values), SetGroups or SetFiringChainString. A value the row
    cannot hold is stored neutral with its ok flag 0 (_property_values), and
    the row is kept (Stage 3e): a stale handle raises ValueError (_call)."""
    h = prop.__dict__.get("_nslot")
    if h is None:
        return
    vals = _property_values(prop)
    # Each value, then its flag (main thread: no reader in between).
    for name, setter in (("MaxCondition_set", _h.combat_set_i),
                         ("MaxCondition", _h.combat_set_f),
                         ("MaxCondition_ok", _h.combat_set_i),
                         ("_groups", _h.combat_set_i),
                         ("groups_ok", _h.combat_set_i),
                         ("_firing_chains", _h.combat_set_id_lists),
                         ("chains_ok", _h.combat_set_i)):
        if "_nslot" in prop.__dict__:
            _call(prop, setter, h, _fid(name), vals[name])
    for name in POWER_PROPERTY_FIELDS:
        if "_nslot" in prop.__dict__:
            _call(prop, _h.combat_set_f, h, _fid(name), vals[name])
    if "_nslot" in prop.__dict__:
        _call(prop, _h.combat_set_i, h, _fid("power_props_ok"),
              vals["power_props_ok"])
    for name, setter in (("MaxRepairPoints", _h.combat_set_f),
                         ("NumRepairTeams", _h.combat_set_i),
                         ("repair_props_ok", _h.combat_set_i)):
        if "_nslot" in prop.__dict__:
            _call(prop, setter, h, _fid(name), vals[name])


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
    g["art_dev_override"] = _art_dev_override_code()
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
#   * each leaf's RIG (push_rig), by every writer of articulated_part's
#     snapshot store (a dict that pushes on write) and by every pose-shaping
#     setter of a template the store holds;
#   * a ship's has-target bit and alert level (owned since Stage 7c:
#     ShipClass._target's OwnedTargetRef writes has_target with its
#     ship_target, `_alert_level` is an OwnedScalar keyed alert_level);
#   * the player (push_player): Game.SetPlayer on the current game, a switch
#     of the current game, and the player's row registering;
#   * the dev override (push_art_dev_override);
#   * a ship's leaf (push_art_leaf, from PartLeafField) and its severed parts
#     (push_art_detached, from part_severance).
# The warp flag is mirrored already (_warp_engine_subsystem / _warp_state).


class _ArtOwner:
    """The weakly referenceable owner of a queued global articulation push
    (a rig, the player, the dev override) made off the main thread."""


_ART = _ArtOwner()


def _rig_entry(part):
    """One part of a rig, as combat_set_rig takes it: (name, anchor or
    None, transition_seconds, {state: (r9 row-major, t3)}, (rotation spread,
    anchor-travel spread)), read the way the articulation step reads the
    template (`target_pose` is `part.pose_for(state)`, identity when unset;
    the spreads are `_swing_spreads`, before the step's noise clamp)."""
    from engine.appc import articulation
    from engine.appc.articulated_part import STATES
    poses = {}
    for state in STATES:
        R, t = articulation.target_pose(part, state)
        poses[state] = (tuple(float(R[i][j]) for i in range(3)
                              for j in range(3)),
                        (float(t[0]), float(t[1]), float(t[2])))
    anchor = part.anchor
    if anchor is not None:
        anchor = (float(anchor[0]), float(anchor[1]), float(anchor[2]))
    rot, trans = articulation._swing_spreads(part)
    return (articulation._part_name(part), anchor,
            float(part.transition_seconds), poses, (float(rot), float(trans)))


def push_rig(leaf, parts) -> None:
    """Push `leaf`'s rig (its snapshot's parts, () for none). A rig the
    push cannot encode (a pose whose math raises: an infinite angle, say)
    is logged once and marked unrepresentable: every ship on that leaf is a
    counted refusal of the articulation step
    (native_subsystems.articulation_refusals()["rig"]) and holds its pose --
    the Python tick would have raised on it every tick instead (our
    design: the load must not fail; Stage 3c Task 12)."""
    if _enabled is not True:
        return
    if _off_main():
        _queue_push(_ART, _push_rig_queued, leaf, "rig")
        return
    try:
        entries = [_rig_entry(p) for p in parts]
    except (TypeError, ValueError, OverflowError, ZeroDivisionError) as e:
        _log_once(("rig", leaf), "articulation: the rig of leaf %r cannot "
                  "be pushed (%r); its ships are refused (they hold their "
                  "pose)" % (leaf, e))
        _h.combat_set_rig_unrepresentable(str(leaf))
        return
    _h.combat_set_rig(str(leaf), entries)


def _push_rig_queued(_owner, leaf) -> None:
    from engine.appc import articulated_part
    push_rig(leaf, articulated_part._BY_LEAF.get(leaf, ()))


def push_all_rigs() -> None:
    """Every snapshotted rig (the mirror just went live)."""
    from engine.appc import articulated_part
    for leaf, parts in list(articulated_part._BY_LEAF.items()):
        push_rig(leaf, parts)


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
    h = p.__dict__.get("_nslot") if hasattr(p, "__dict__") else None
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


def _art_dev_override_code() -> int:
    from engine.appc import articulation
    from engine.appc.articulated_part import STATES
    state = articulation.dev_override()
    return -1 if state is None else STATES.index(state)


def push_art_dev_override() -> None:
    """articulation's dev override changed (set_dev_override, reset)."""
    if _enabled is not True:
        return
    if _off_main():
        _queue_push(_ART, _push_dev_override_queued, None, "art_override")
        return
    from engine.appc import articulation
    _h.combat_set_art_dev_override(articulation.dev_override())


def _push_dev_override_queued(_owner, _arg) -> None:
    push_art_dev_override()


def push_art_leaf(obj) -> None:
    """`obj`'s hardpoint leaf (ObjectClass._articulation_leaf: None until
    resolved) into its Object row. A non-string leaf (a test double's) is
    pushed as not resolved."""
    h = obj.__dict__.get("_nslot")
    if h is None or (h >> _KIND_SHIFT) != _kind("Object"):
        return
    if _off_main():
        _queue_push(obj, _push_art_leaf_queued, None, "art_leaf")
        return
    leaf = obj.__dict__.get("_articulation_leaf")
    # Lowercased: articulation.rig_for looks the rig up lowercased (a leaf
    # written directly may be mixed-case; leaf_for's never is).
    _call(obj, _h.combat_set_art_leaf, h,
          leaf.lower() if isinstance(leaf, str) else None)


def _push_art_leaf_queued(obj, _arg) -> None:
    push_art_leaf(obj)


def push_art_detached(ship) -> None:
    """`ship`'s severed part names (part_severance: `_parts_detached`,
    None or a set of names) into its Object row: sever and reset_ship call
    this after each change."""
    h = ship.__dict__.get("_nslot")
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
# ArtShipState). OWNED by a ship's Object row: OwnedPoseMap is the Python
# side of both dicts (read fresh, written whole); art_poses /
# art_transitions are the readers' path. The C++ step writes the row and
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
    if ship.__dict__.get("_nslot") != h:
        return
    if _leaf_known(ship) is not None and h not in _slot_names:
        _slot_names[h] = tuple(_pose_names(ship))
    if flipped:
        from engine.appc import hull_bounds
        hull_bounds.sync_native_pieces(
            ship, tuple(_pose_names(ship)) if _posed_flag(ship) else ())


# ── K3: the torpedo table ────────────────────────────────────────────────────
# One native row per in-flight torpedo, in projectiles._active order
# (torpedo_table.h). Torpedoes have no Object row (they hide `_radius` and
# `_containing_set` behind properties, _hidden_fields), so they are their own
# kind, synced at the _ActiveList hooks beside the TorpedoScan rows:
# torpedo_row_add at append, torpedo_row_drop at remove/pop, and every other
# list mutation marks the table dirty (torpedo_table_mark_dirty). A dirty
# table KEEPS its rows; torpedo_table_rebuild reorders them into list order
# (combat_torp_reorder) before K3 or the feed reads it (native App layer
# Stage 3c §3.2, our design). Only reset and forget_rows empty it
# (torpedo_table_clear), handing the owned values back first.
#
# The table follows the MIRROR: the render feed (torpedo_feed) and K3 both
# read it. Its rows are made only while the mirror is live (torpedo_row_add
# and torpedo_table_rebuild, the two that make them, wait for configure();
# a torpedo launched before it gets its row at the first rebuild), so, as
# an object's `_nslot` (Stage 7a D1), a torpedo has `_k3_row` only while
# its row is pushed, and nothing that reads one tests the mirror.
#
# A torpedo's row handle is `_k3_row` in its __dict__. The row OWNS what the
# kernel writes (`_age`, `_velocity`, `_last_seen_target_pos`,
# `_last_target_vel`, `_mount_key`: OwnedTorpFloat / OwnedTorpPoint /
# OwnedMountKey, Stage 3c §3.1) and, since Stage 7b Task 5, the config it
# reads (`_ttl`, `_guidance_*`, `_max_angular_accel`, `_damage`,
# `_damage_radius_factor`, `_target_ship`, `_target_offset`: _TORP_OWNED).
# The only fields still pushed while the torpedo has a row are
# `_source_ship` / `_containing_set`, from their Torpedo properties
# (push_torpedo_field), which can always be named (-2 at worst). A pushed
# value the row cannot hold sets the field's "unrepresentable" bit instead
# (the kernel refuses such a torpedo); a later good push clears it. An
# owned field refuses such a value at its setter (TypeError, counted in
# setter_refusals).

_k3_dirty = True
# handle -> torpedo, for every row in the table.
_k3_rows: dict = {}
# Torpedoes whose last put met a referent's stale handle (_torp_put: a
# test bug, spec 2026-11-18 §8 item 6), left row-less. A rebuild does not
# put them again, so `_StaleReferent` is raised once, not at every rebuild
# (Stage 7b Task 6, the Task 5 re-review's N-b; our design); clearing the
# table (forget_rows, reset) forgets them, and the next rebuild tries again.
_k3_refused = weakref.WeakSet()
_torp_fids: dict = {}


class _Unrepresentable(Exception):
    pass


def _tfid(name: str) -> int:
    fid = _torp_fids.get(name)
    if fid is None:
        _torp_fids.update(_h.combat_torp_field_names())
        fid = _torp_fids[name]
    return fid


def _num(v) -> float:
    """A number Python's own arithmetic and compares treat as this double:
    a float, or an int / bool that converts exactly. Anything else (a str,
    None, a huge int) the row cannot hold."""
    if type(v) is float:
        return v
    if isinstance(v, (int, float)):
        try:
            f = float(v)
        except OverflowError:
            raise _Unrepresentable
        if f == v:
            return f
    raise _Unrepresentable


def _point(v) -> tuple:
    if not isinstance(v, TGPoint3):
        raise _Unrepresentable
    return (_num(v.x), _num(v.y), _num(v.z))


_NO_POINT = (0.0, 0.0, 0.0)


def _enc_velocity(t, v):
    return (True,) + _point(v)


def _enc_offset(t, v):
    """Read by `isinstance(v, TGPoint3)` (`_target_offset` in
    _steer_point): anything else is unset."""
    if isinstance(v, TGPoint3):
        return (True,) + _point(v)
    return (False,) + _NO_POINT


def _enc_none_or_point(t, v):
    """`_last_seen_target_pos`, `_last_target_vel` (owned, Stage 3c: their
    setters already refused anything but None or a TGPoint3)."""
    if v is None:
        return (False,) + _NO_POINT
    return (True,) + _point(v)


def _enc_ref(target):
    def enc(t, v):
        if v is None:
            return REF_NONE
        return _handle_of(v, target)
    return enc


def _enc_mount(t, key):
    """`_mount_key` `(target, x, y, z, sub)` or None as the row takes it:
    (set, target ref, subsystem ref, x, y, z). The row decides the
    attributed flag (_steer_point's `key[0] is target`) against its own
    target ref (Stage 3c §3.1)."""
    if key is None:
        return (False, REF_NONE, REF_NONE) + _NO_POINT
    try:
        target, x, y, z, sub = key
    except (TypeError, ValueError):
        raise _Unrepresentable
    xyz = (_num(x), _num(y), _num(z))
    return ((True,
             REF_NONE if target is None else _handle_of(target, "Object"),
             REF_NONE if sub is None else _handle_of(sub, "Subsystem"))
            + xyz)


# Python attribute -> (encoder, row setter kind, combat_torp_dump key).
_TORP_FIELDS = {
    "_age": (lambda t, v: _num(v), "f", "age"),
    "_ttl": (lambda t, v: _num(v), "f", "ttl"),
    "_guidance_lifetime": (lambda t, v: _num(v), "f", "guidance_lifetime"),
    "_guidance_initial": (lambda t, v: _num(v), "f", "guidance_initial"),
    "_max_angular_accel": (lambda t, v: _num(v), "f", "max_angular_accel"),
    "_velocity": (_enc_velocity, "v", "vel"),
    "_target_offset": (_enc_offset, "v", "target_offset"),
    "_last_seen_target_pos": (_enc_none_or_point, "v", "last_seen"),
    "_last_target_vel": (_enc_none_or_point, "v", "last_tvel"),
    "_target_ship": (_enc_ref("Object"), "r", "target"),
    "_source_ship": (_enc_ref("Object"), "r", "source"),
    "_containing_set": (_enc_ref("Set"), "r", "cset"),
    "_mount_key": (_enc_mount, "m", None),
    # The hit K3 applies at DONE (native damage Task 4).
    "_damage": (lambda t, v: _num(v), "f", "damage"),
    "_damage_radius_factor": (lambda t, v: _num(v), "f",
                              "damage_radius_factor"),
}
# The fields the ROW owns while the torpedo has one (native App layer Stage
# 3c, spec §3.1; since Stage 7b Task 5 the config too, spec 2026-11-18 B7;
# our design): OwnedTorpFloat / OwnedTorpPoint / OwnedMountKey /
# OwnedTorpRef / OwnedTorpOffset descriptors, whose value is in the
# torpedo's __dict__ only while it has no row. In HAND-BACK order:
# `_mount_key` before `_target_ship`, whose keep an attributed key's target
# is read from when that target's row is gone (_torp_hand_back).
_TORP_OWNED = ("_age", "_velocity", "_last_seen_target_pos",
               "_last_target_vel", "_mount_key", "_ttl",
               "_guidance_lifetime", "_guidance_initial",
               "_max_angular_accel", "_damage", "_damage_radius_factor",
               "_target_offset", "_target_ship")


_UNSET_FIELD = object()


def _torp_value(t, name):
    """The Python value a field mirrors (for an owned field, the row-less
    value in __dict__), or _UNSET_FIELD."""
    if name == "_source_ship":
        return getattr(t, "_src", None)
    if name == "_containing_set":
        return getattr(t, "_cset", None)
    return t.__dict__.get(name, _UNSET_FIELD)


def _torp_live(h: int) -> bool:
    try:
        _h.combat_torp_dump(h)
    except ValueError:
        return False
    return True


def _torp_lost(t) -> None:
    """The torpedo's row is gone under it (a combat_clear without
    forget_rows): it has no row, its owned values went with it, and the
    table no longer matches the list."""
    h = t.__dict__.pop("_k3_row", None)
    if _k3_rows.get(h) is t:
        del _k3_rows[h]
    torpedo_table_mark_dirty()


def _torp_push(t, h, name, value) -> None:
    """`value` into field `name` of torpedo row `h`. Every value that
    reaches here is one the row holds (Stage 7b Task 6; our design): an
    owned field's setter validated it, its row-less __dict__ value
    included, and the two pushed refs (`_source_ship`, `_containing_set`)
    encode any value (-2 at worst). So the old "unrepresentable" mark is
    never set from Python (the kernel's rule for it stays: the binding
    can still set it), and an encoder's _Unrepresentable is a bug that
    escapes."""
    enc, how, _ = _TORP_FIELDS[name]
    fid = _tfid(name)
    v = enc(t, value)
    try:
        if how == "f":
            _h.combat_torp_set_f(h, fid, v)
        elif how == "v":
            _h.combat_torp_set_v(h, fid, *v)
        elif how == "r":
            _torp_push_ref(t, h, fid, value, v)
        else:
            _torp_push_mount(t, h, value, v)
    except _StaleReferent:
        raise
    except ValueError:
        _torp_lost(t)


class _StaleReferent(ValueError):
    """A torpedo field's referent (a ship, a set) has a stale handle (Stage
    3e; our design): a ValueError, as every stale handle raises, that the
    torpedo pushes re-raise -- they lose the torpedo's row (_torp_lost)
    only for the torpedo's OWN stale handle."""


def _torp_push_ref(t, h, fid, value, ref) -> None:
    try:
        _h.combat_torp_set_ref(h, fid, ref)
    except ValueError as e:
        if ref < 0 or not _torp_live(h):
            raise
        raise _StaleReferent(e) from e      # the referent's handle is stale


def _torp_push_mount(t, h, key, v) -> None:
    """`v` is _enc_mount's. A stale torpedo row raises ValueError (the
    caller loses the row); a referent whose handle went stale under it (a
    combat_clear without forget_rows) raises it too, past the caller
    (Stage 3e; before it the referent was dropped)."""
    try:
        _h.combat_torp_set_mount(h, *v)
    except ValueError as e:
        if not _torp_live(h):
            raise
        raise _StaleReferent(e) from e


class _OwnedTorp(_h.OwnedDescr):
    """A Torpedo field the torpedo's TABLE row owns (native App layer Stage
    3c, spec §3.1; our design), the torpedo flavour of 3b's OwnedField: the
    row is keyed by `_k3_row`, not the Object row `_nslot` (torpedoes have
    none). While the torpedo has a row the row is the only copy: a read is
    built from the row at the getter, a write pushes and stores nothing in
    __dict__. With no row it is a plain __dict__ attribute (AttributeError
    if never set); `_torp_put` moves the value into a new row, and
    `_torp_hand_back` moves it out before the row is dropped or cleared. A
    value the row cannot hold raises TypeError at the setter, row or not
    (Stage 3c §4.1's rule: the engine writers store only representable
    values), counted in setter_refusals (Stage 7b, spec 2026-11-18 §5.2:
    `_cannot_hold`). Off the main thread a write is queued with its value,
    as OwnedField's, and that thread reads its own queued writes back
    (read-your-writes, Stage 7b §5.4: `_torp_queued_value`); the main
    thread reads the row until the drain. `_enabled` is not read: a torpedo
    has a row only while the mirror is live (every clear hands back
    first).

    THE READ IS C (Stage 7b Task 5 review M1, the controller's ruling; the
    Q5 option A of spec 2026-11-18 §3.1 applied to the torpedo table; our
    design): the base `_dauntless_host.OwnedDescr` answers the row path of
    a float, a point or a ref (owned_descr.cc's torpedo-table kinds) with
    the same table read `_value` makes, and calls `_get_slow` -- this
    body, the reference -- for every other case. `_c_shape` arms a class
    only while its read is exactly the replicated one (OwnedMountKey's
    never is)."""

    __slots__ = ("_name", "_fid")

    def __set_name__(self, owner, name) -> None:
        self._name = name
        self._fid = None

    def _c_shape(self) -> tuple:
        """(kind, sub) the C read serves this descriptor as: never, unless
        a kind below says its read is exactly the one replicated."""
        return _C_NEVER, 0

    def _arm(self) -> None:
        """Arm the C read (OwnedDescr._c_arm), once, at the first instance
        read: the kind `_c_shape` names and the torpedo field id, or never
        for a name the build's table has no field for."""
        kind, sub = self._c_shape()
        fid = 0
        if kind != _C_NEVER:
            try:
                fid = self._f()
            except (KeyError, AttributeError):
                kind, sub = _C_NEVER, 0
        _arm_checked(self, kind, fid, sub)

    def _get_slow(self, obj, owner=None):
        """The read: the row (or this thread's queued write), a stale
        handle's dict copy, or the dict."""
        if obj is None:
            return self
        d = obj.__dict__
        h = d.get("_k3_row")
        if h is not None:
            if _owned_pending and _get_ident() != _MAIN_IDENT:
                v = _torp_queued_value(self, obj)   # read-your-writes
                if v is not _UNSET_FIELD:
                    return v
            try:
                return self._value(obj, h)
            except ValueError:
                pass            # a stale handle: the dict copy, if any
        try:
            return d[self._name]
        except KeyError:
            raise AttributeError(self._name) from None

    def __set__(self, obj, value) -> None:
        enc = self._encode(value)
        h = obj.__dict__.get("_k3_row")
        if h is not None and _get_ident() != _MAIN_IDENT:
            _queue_owned(obj, _push_torp_owned_queued, (self, value),
                         self._name)
        else:
            self._store(obj, h, value, enc)

    def _store(self, obj, h, value, enc) -> None:
        """The write itself: into row `h`, or __dict__ with no row; then
        `_written` (what else follows the value), at that same moment."""
        if h is None:
            obj.__dict__[self._name] = value
        else:
            self._push(obj, h, value, enc)
        self._written(obj, value)

    def _written(self, obj, value) -> None:
        pass

    def _push(self, obj, h, value, enc) -> None:
        try:
            self._write(h, enc)
        except ValueError:
            _torp_lost(obj)     # the row is gone: the value stays Python's
            obj.__dict__[self._name] = value

    def _f(self) -> int:
        f = self._fid
        if f is None:
            f = self._fid = _tfid(self._name)
        return f

    def _hand_back(self, obj, h) -> None:
        """The row's value into __dict__ (ValueError: a stale handle)."""
        obj.__dict__[self._name] = self._value(obj, h)

    def _value(self, obj, h):
        return self._read(h)

    def _moved_in(self, obj, value) -> None:
        """`_torp_put` moved `value` (this field's __dict__ value) into a
        new row."""

    def _drain_refuses(self, value) -> bool:
        """Would the drain refuse a queued write of `value` (a referent
        whose handle is stale: `_StaleReferent`)? The read-your-writes
        overlay skips such a write (`_torp_queued_value`). A scalar or
        point never is (the setter validated it)."""
        return False


class OwnedTorpFloat(_OwnedTorp):
    """A float the torpedo row owns (`_age`). A write must be a number the
    row holds exactly (_num): anything else raises TypeError."""

    __slots__ = ()

    def _encode(self, value):
        try:
            return _num(value)
        except _Unrepresentable:
            raise _cannot_hold(self, value, "not a number the torpedo row "
                               "holds exactly") from None

    def _read(self, h):
        return _h.combat_torp_get_f(h, self._f())

    def _write(self, h, v) -> None:
        _h.combat_torp_set_f(h, self._f(), v)

    def _c_shape(self) -> tuple:
        cls = type(self)
        if (cls._get_slow is _OwnedTorp._get_slow
                and cls._value is _OwnedTorp._value
                and cls._read is OwnedTorpFloat._read):
            return _C_TORP_FLOAT, 0
        return _C_NEVER, 0


class OwnedTorpPoint(_OwnedTorp):
    """A point the torpedo row owns (native App layer Stage 3c, spec §3.1;
    our design): `_velocity` (`optional=False`: always a TGPoint3) and the
    guide points `_last_seen_target_pos`, `_last_target_vel`
    (`optional=True`: a TGPoint3 or None). A read is a
    FRESH TGPoint3 built at the getter (programme §5.4: points stay Python
    values), or None, so editing the point read changes nothing. Anything
    else written raises TypeError (the old encoding marked it
    unrepresentable)."""

    __slots__ = ("_optional",)

    def __init__(self, optional: bool) -> None:
        self._optional = optional

    def _encode(self, value):
        if value is None and self._optional:
            return (False,) + _NO_POINT
        try:
            return (True,) + _point(value)
        except _Unrepresentable:
            raise _cannot_hold(self, value, "not a TGPoint3%s" % (
                " or None" if self._optional else "")) from None

    def _read(self, h):
        xyz = _h.combat_torp_get_v(h, self._f())
        return None if xyz is None else TGPoint3(*xyz)

    def _write(self, h, v) -> None:
        _h.combat_torp_set_v(h, self._f(), *v)

    def _c_shape(self) -> tuple:
        # An unset row reads None (`_read`), for an optional point and for
        # `_velocity` alike (the table never holds that one unset).
        cls = type(self)
        if (cls._get_slow is _OwnedTorp._get_slow
                and cls._value is _OwnedTorp._value
                and cls._read is OwnedTorpPoint._read):
            return _C_TORP_POINT, 1
        return _C_NEVER, 0


class OwnedMountKey(_OwnedTorp):
    """`Torpedo._mount_key`, owned by the torpedo row (native App layer
    Stage 3c, spec §3.1; our design): `_steer_point`'s once-per-shot answer
    `(target, x, y, z, mount subsystem or None)`, or None.

    The row holds the target's Object handle, the offset and the mount's
    Subsystem handle; its attributed flag (`key[0] is _target_ship`) is the
    row's own compare against its target handle, made again whenever either
    is written (no Python re-push on a `_target_ship` write).

    Read: a FRESH tuple built from the row. An attributed key's target IS
    the torpedo's `_target_ship`, read from that field (so a target with no
    row of its own still reads as itself); otherwise each ref is its
    handle's row_object, None for -1, and for a ref the row reads
    -2 (a referent the mirror could not name when Python wrote it) the
    object at that place of the key
    Python last wrote, kept in `<name>_keep`.

    Liveness (3b's OwnedRef rule, SDK-forced the referents stay alive, the
    design ours): every Python write also keeps what it was given in the
    NON-owned key `<name>_keep`. A key K3 attributes names the torpedo's
    own target and one of its subsystems, both kept alive elsewhere.
    ⚠️ That keep is also where a -2 ref's object comes from: a C++ writer
    must not store -2 (K3 never does: it attributes only named refs).

    Write: None or a 5-sequence whose x, y, z are numbers the row holds
    exactly; anything else raises TypeError."""

    __slots__ = ("_keep",)

    def __set_name__(self, owner, name) -> None:
        super().__set_name__(owner, name)
        self._keep = name + "_keep"

    def _encode(self, value):
        if value is None:
            return None
        try:
            target, x, y, z, sub = value
            xyz = (_num(x), _num(y), _num(z))
        except (TypeError, ValueError, _Unrepresentable):
            raise _cannot_hold(self, value, "not None or (target, x, y, z, "
                               "subsystem)") from None
        return (target,) + xyz + (sub,)

    def _push(self, obj, h, value, enc) -> None:
        try:
            _torp_push_mount(obj, h, enc, _enc_mount(obj, enc))
        except _StaleReferent:
            raise
        except ValueError:
            _torp_lost(obj)     # the row is gone: the value stays Python's
            obj.__dict__[self._name] = value

    def _written(self, obj, value) -> None:
        d = obj.__dict__
        if value is None or d.get("_k3_row") is None:
            d.pop(self._keep, None)     # __dict__[name] holds it, if any
        else:
            d[self._keep] = value       # liveness, and the -2 refs' objects

    def _moved_in(self, obj, value) -> None:
        self._written(obj, value)

    def _drain_refuses(self, value) -> bool:
        if value is None:
            return False
        target, sub = value[0], value[4]
        return ((target is not None and _stale_referent(target, "Object"))
                or (sub is not None and _stale_referent(sub, "Subsystem")))

    def _value(self, obj, h):
        key = _h.combat_torp_get_mount(h)
        if key is None:
            return None
        attributed, target, x, y, z, sub = key
        d = obj.__dict__
        kept = d.get(self._keep)
        if attributed:
            # The ROW's `_target_ship` (the key's target is that field's,
            # by the row's own compare): its object, or its keep for a
            # target whose row is gone. Never an off-main queued target:
            # the attribution was decided against the row's.
            target = type(obj)._target_ship._value(obj, h)
        else:
            target = self._ref(target, kept, 0)
        return (target, x, y, z, self._ref(sub, kept, 4))

    @staticmethod
    def _ref(handle, kept, i):
        if handle == REF_NONE:
            return None
        if handle >= 0:
            return _h.combat_row_object(handle)
        return None if kept is None else kept[i]

    def _hand_back(self, obj, h) -> None:
        super()._hand_back(obj, h)
        obj.__dict__.pop(self._keep, None)  # __dict__[name] holds it now


class OwnedTorpRef(_OwnedTorp):
    """`Torpedo._target_ship`, owned by the torpedo row (native App layer
    Stage 7b Task 5, spec 2026-11-18 B7 and §5.1; our design), the torpedo
    flavour of OwnedRef: the row holds the referent's Object handle, -1 for
    None, or -2 for a referent the mirror cannot name (unregistered, or of
    another kind).

    Read: a handle -> its object (combat_row_object); -1 -> None; -2 (as
    written, or a referent whose row has gone since: combat_torp_get_ref
    re-checks) -> the object kept in `<name>_keep`. So a target the mirror
    cannot name reads back as itself. SDK-forced: the SDK reader is
    `Torpedo.GetTargetID` (AI/Preprocessors.py:707, natively
    weapon_too_dangerous), which needs the target OBJECT back even when it
    has no row (SWIG's Torpedo has a SetTarget and no GetTarget; ours has
    neither). Write: every value is representable (-2 at worst), so none
    is refused; the referent written is kept in
    `<name>_keep` (liveness, and the -2 read), never `__dict__[name]`.

    A referent whose own handle is stale raises past the setter
    (_StaleReferent, as the old TorpedoField push: Stage 3e), nothing
    written. ⚠️ A C++ writer must not store -2 here: the keep would name an
    object the row does not (K3 never writes the target)."""

    __slots__ = ("_keep", "_target")

    def __init__(self, target: str = "Object") -> None:
        self._target = target

    def __set_name__(self, owner, name) -> None:
        super().__set_name__(owner, name)
        self._keep = name + "_keep"

    def _encode(self, value):
        return value

    def _push(self, obj, h, value, enc) -> None:
        ref = REF_NONE if value is None else _handle_of(value, self._target)
        try:
            _torp_push_ref(obj, h, self._f(), value, ref)
        except _StaleReferent:
            raise
        except ValueError:
            _torp_lost(obj)     # the row is gone: the value stays Python's
            obj.__dict__[self._name] = value

    def _written(self, obj, value) -> None:
        d = obj.__dict__
        if value is None or d.get("_k3_row") is None:
            d.pop(self._keep, None)     # __dict__[name] holds it, if any
        else:
            d[self._keep] = value       # liveness, and the -2 read

    def _moved_in(self, obj, value) -> None:
        self._written(obj, value)

    def _drain_refuses(self, value) -> bool:
        return value is not None and _stale_referent(value, self._target)

    def _value(self, obj, h):
        t = _h.combat_torp_get_ref(h, self._f())
        if t == REF_NONE:
            return None
        if t >= 0:
            return _h.combat_row_object(t)
        return obj.__dict__.get(self._keep)

    def _c_shape(self) -> tuple:
        cls = type(self)
        if (cls._get_slow is _OwnedTorp._get_slow
                and cls._value is OwnedTorpRef._value):
            return _C_TORP_REF, 0
        return _C_NEVER, 0

    def _hand_back(self, obj, h) -> None:
        super()._hand_back(obj, h)
        obj.__dict__.pop(self._keep, None)  # __dict__[name] holds it now


class OwnedTorpOffset(_OwnedTorp):
    """`Torpedo._target_offset`, owned by the torpedo row (native App layer
    Stage 7b Task 5, spec 2026-11-18 B7 and §5.1; our design): a TGPoint3
    the row holds as a set point; anything else is "no offset" to the row,
    as `_steer_point`'s `isinstance(v, TGPoint3)` test reads it (K3 steers
    at the hull centre).

    Read: a set point -> a FRESH TGPoint3 (editing it changes nothing: a
    writer writes a whole value); unset -> the non-TGPoint3 value written,
    kept in `<name>_keep`, or None. So an offset that is no TGPoint3 reads
    back as itself, as the old TorpedoField did (the SDK's own setter,
    SetTargetOffset, stores None for one). A TGPoint3 whose components the
    row cannot hold exactly (a non-number put in its slot) is refused,
    counted."""

    __slots__ = ("_keep",)

    def __set_name__(self, owner, name) -> None:
        super().__set_name__(owner, name)
        self._keep = name + "_keep"

    def _encode(self, value):
        if not isinstance(value, TGPoint3):
            return (False,) + _NO_POINT
        try:
            return (True,) + _point(value)
        except _Unrepresentable:
            raise _cannot_hold(self, value, "a TGPoint3 whose components "
                               "are not numbers") from None

    def _read(self, h):
        xyz = _h.combat_torp_get_v(h, self._f())
        return None if xyz is None else TGPoint3(*xyz)

    def _write(self, h, v) -> None:
        _h.combat_torp_set_v(h, self._f(), *v)

    def _written(self, obj, value) -> None:
        d = obj.__dict__
        if (value is None or isinstance(value, TGPoint3)
                or d.get("_k3_row") is None):
            d.pop(self._keep, None)     # __dict__[name] holds it, if any
        else:
            d[self._keep] = value       # the unset row's value, as given

    def _moved_in(self, obj, value) -> None:
        self._written(obj, value)

    def _value(self, obj, h):
        p = self._read(h)
        if p is not None:
            return p
        return obj.__dict__.get(self._keep)

    def _c_shape(self) -> tuple:
        # A set point in C; an unset row is the slow body's (the keep).
        cls = type(self)
        if (cls._get_slow is _OwnedTorp._get_slow
                and cls._value is OwnedTorpOffset._value
                and cls._read is OwnedTorpOffset._read):
            return _C_TORP_POINT, 0
        return _C_NEVER, 0

    def _hand_back(self, obj, h) -> None:
        super()._hand_back(obj, h)
        obj.__dict__.pop(self._keep, None)  # __dict__[name] holds it now


def _push_torp_owned_queued(obj, arg) -> None:
    field, value = arg
    h = obj.__dict__.get("_k3_row")
    if h is not None and _k3_rows.get(h) is not obj:
        h = None
    field._store(obj, h, value, field._encode(value))


def _stale_referent(value, target: str) -> bool:
    """Is `value` a referent the torpedo table's ref write would refuse: it
    names a row of kind `target` (its handle, `_handle_of`) that is no
    longer that object's live row (combat_row_object answers another
    object or None: freed, forgotten, a stale generation)? -2 (no row) and
    None never are."""
    t = _handle_of(value, target)
    return t >= 0 and _h.combat_row_object(t) is not value


def _torp_queued_value(field, obj):
    """Read-your-writes for a torpedo field off the main thread (Stage 7b
    Task 5, spec 2026-11-18 §5.4; our design): the value of `obj`'s latest
    queued write of `field` the drain would apply, or _UNSET_FIELD (none
    queued: read the row). Every torpedo write is a whole value, so the
    latest one IS what the drain leaves; one the drain would refuse (a
    stale referent: `_drain_refuses`, logged there) is skipped, as
    `_queued_view` skips a refused write (review N1). A list, dict, set or
    TGPoint3 is handed out as a copy (_copy_queued: never the caller's
    object)."""
    found = _UNSET_FIELD
    for ref, fn, arg, _label in tuple(_pending_pushes):  # one atomic copy
        if fn is _push_torp_owned_queued and arg[0] is field \
                and ref() is obj and not field._drain_refuses(arg[1]):
            found = arg[1]
    if found is _UNSET_FIELD:
        return found
    return _copy_queued(found)


def _torp_hand_back(t, h) -> None:
    """Every owned field of torpedo `t` from row `h` into its __dict__, for
    a row about to be dropped or cleared. A stale row: nothing to read."""
    cls = type(t)
    for name in _TORP_OWNED:
        field = getattr(cls, name, None)
        if isinstance(field, _OwnedTorp):
            try:
                field._hand_back(t, h)
            except ValueError:
                return


def _push_torpedo_field_at_drain(t, name: str, _value) -> None:
    """push_torpedo_field queued off the main thread: the property's value
    AT THE DRAIN (_torp_value), into the row the torpedo has then."""
    h = t.__dict__.get("_k3_row")
    if h is None or _k3_rows.get(h) is not t:
        return
    value = _torp_value(t, name)
    if value is not _UNSET_FIELD:
        _torp_push(t, h, name, value)


@_main_or_queue("push_torpedo_field", replay=_push_torpedo_field_at_drain)
def push_torpedo_field(t, name: str, value) -> None:
    """A Torpedo property (`_source_ship`, `_containing_set`) was written:
    push it if the torpedo has a row."""
    h = t.__dict__.get("_k3_row")
    if h is not None:
        _torp_push(t, h, name, value)


def _torp_put(t) -> None:
    """A new row for `t`, every field pushed from Python; the owned fields'
    values then live in the row only."""
    d = t.__dict__
    xi, xg = d.get("_xform", (-1, -1))
    h = _h.combat_torp_add(xi, xg, _scan_id(t))
    d["_k3_row"] = h
    _k3_rows[h] = t
    try:
        for name in _TORP_FIELDS:
            value = _torp_value(t, name)
            if value is not _UNSET_FIELD and d.get("_k3_row") == h:
                _torp_push(t, h, name, value)
    except (_StaleReferent, _Unrepresentable):
        # A referent's stale handle (a test bug: spec 2026-11-18 §8 item
        # 6), or a value no setter checked (_torp_push): the new row is
        # dropped before the error escapes, so no owned
        # field reads its defaults while __dict__ holds the real value
        # (Stage 7b Task 5 review L2): the torpedo stays row-less.
        try:
            _h.combat_torp_drop(h)
        except ValueError:
            pass
        if d.get("_k3_row") == h:
            _torp_lost(t)
        _k3_refused.add(t)
        raise
    if d.get("_k3_row") != h:
        return                  # lost on the way: Python keeps every value
    cls = type(t)
    for name in _TORP_OWNED:
        value = d.pop(name, _UNSET_FIELD)
        field = getattr(cls, name, None)
        if value is not _UNSET_FIELD and isinstance(field, _OwnedTorp):
            field._moved_in(t, value)
    _torp_push_visual(t, h)


def _scan_id(t):
    """The torpedo's incoming-torpedo scan key (projectiles._scan_put's
    GetObjID), which K3 writes its new velocities under (Stage 3c §3.3; our
    design: the kernel keeps the scan row's velocity current at DONE);
    None for an id the row cannot hold (not an int64 int), which the
    kernel then writes nothing for."""
    tid = t.GetObjID()
    if type(tid) is int and -(1 << 63) <= tid < (1 << 63):
        return tid
    return None


def _torp_visual_tuple(t):
    """The 21-tuple `combat_torp_set_visual` takes, from the torpedo's cached
    static record plus its current `_id` (assigned by `register`, AFTER
    Create*Model), or None when it has no record or `_id` is no int."""
    rec = t.__dict__.get("_vis_native")
    if rec is None:
        return None
    try:
        tid = int(t._id)
    except Exception:
        return None
    return rec[:16] + (tid,) + rec[16:]


def _torp_push_visual(t, h) -> None:
    """The torpedo's record into row `h`; no record (none cached, or an
    `_id` that is no int) clears the row's (None)."""
    v = _torp_visual_tuple(t)
    try:
        _h.combat_torp_set_visual(h, v)
    except (TypeError, ValueError, OverflowError, RuntimeError):
        # RuntimeError: pybind's cast_error (an int past int64).
        # All-or-nothing: the row keeps NO record, not the one before it
        # (the default from Torpedo.__init__): the feed skips the torpedo
        # ("no_visual") rather than draw a stale record.
        try:
            _h.combat_torp_set_visual(h, None)
        except ValueError:
            pass        # a stale row: nothing to clear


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
    order: model, then `register`) is pushed by `_torp_put` at row-add and
    at every rebuild. Before any model the record is DEFAULT_TORPEDO_VISUAL
    (set by Torpedo.__init__)."""
    d = t.__dict__
    d.pop("_vis_native", None)
    try:
        d["_vis_native"] = _torp_visual_record(t)
    except Exception:
        pass            # unreadable: no record; the push below clears the row's
    h = d.get("_k3_row")
    if h is not None and _k3_rows.get(h) is t and available():
        _torp_push_visual(t, h)


def _torp_table_dirty_at_drain(_t) -> None:
    """torpedo_row_add / torpedo_row_drop queued off the main thread: the
    drain does not replay the append or remove (out of order with the main
    thread's own, it would put the rows out of the list's order) but marks
    the table dirty, so the next read rebuilds it from `_active` as it is
    then (_k3_table_current also rebuilds on a row-count mismatch before
    the drain). Stage 3e §2.6; our design."""
    torpedo_table_mark_dirty()


@_main_or_queue("torpedo_row_add", replay=_torp_table_dirty_at_drain)
def torpedo_row_add(t) -> None:
    """`_active.append(t)`: a row at the end, unless the table is dirty (the
    rebuild will include it) or `t` already has one (appended twice: the
    list now holds it twice, so the table is rebuilt). None before the
    first configure(): the table's rows exist only while the mirror is
    live."""
    if _enabled is not True or _k3_dirty:
        return
    h = t.__dict__.get("_k3_row")
    if h is not None and _k3_rows.get(h) is t:
        torpedo_table_mark_dirty()
        return
    _torp_put(t)


@_main_or_queue("torpedo_row_drop", replay=_torp_table_dirty_at_drain)
def torpedo_row_drop(t) -> None:
    """`_active.remove(t)` / `pop`: hand its owned values back, then drop
    its row."""
    d = getattr(t, "__dict__", None)
    if d is None:
        return
    h = d.get("_k3_row")
    if h is None:
        return
    if _k3_rows.get(h) is t:
        _torp_hand_back(t, h)
        del _k3_rows[h]
        _h.combat_torp_drop(h)
    d.pop("_k3_row", None)


def torpedo_table_mark_dirty() -> None:
    """`_active` changed in a way the rows cannot follow one at a time: the
    table's order is no longer the list's. Its rows are KEPT, with every
    value they own (Stage 3c §3.2, our design); torpedo_table_rebuild
    reorders them before anything reads the table again."""
    global _k3_dirty
    _k3_dirty = True


def torpedo_table_clear() -> None:
    """Empty the table: a test's reset, or the mirror about to be
    cleared (forget_rows). Every row's owned
    values are handed back first, while the rows are still readable, so a
    torpedo keeps them in its __dict__ (rows are made again by the next
    rebuild). Stage 3c §3.2; our design."""
    global _k3_dirty
    _k3_dirty = True
    _k3_refused.clear()
    ok = available()
    for h, t in list(_k3_rows.items()):
        d = t.__dict__
        if d.get("_k3_row") == h:
            if ok:
                _torp_hand_back(t, h)
            d.pop("_k3_row", None)
    _k3_rows.clear()
    if ok:
        _h.combat_torp_clear()


def torpedo_table_rebuild(active, dedupe=False) -> int:
    """Make the table hold `active`'s torpedoes (projectiles._active), in
    list order: rows of torpedoes still in the list are KEPT (data
    untouched), torpedoes with no row get one (_torp_put; not one in
    `_k3_refused`), rows of
    torpedoes no longer in it are handed back and dropped, then one
    combat_torp_reorder puts the rows in list order. A no-op before the
    first configure() (rows only while the mirror is live). A torpedo in
    the list TWICE (update_all advances it twice a tick) leaves the table
    dirty, rows untouched: one row cannot stand for it. `dedupe` (the
    render feed's and K3's, _k3_table_current): give each torpedo one row,
    at its first place, and leave the table NOT dirty (K3 steps it once and
    refuses the repeated entry, `table`). Returns how many entries of
    `active` were left out as repeats."""
    global _k3_dirty
    if _enabled is not True:
        return 0
    from engine.appc.projectiles import Torpedo
    torps, seen = [], set()
    repeats = 0
    for t in active:
        if isinstance(t, Torpedo):
            if id(t) in seen:
                if not dedupe:
                    _k3_dirty = True
                    return 0
                repeats += 1
                continue
            seen.add(id(t))
            torps.append(t)
    # A row a combat_clear freed under its torpedo is gone with its values:
    # the torpedo is row-less (it gets a new row below).
    live = set(_h.combat_torp_handles())
    keep = set()
    for t in torps:
        d = t.__dict__
        h = d.get("_k3_row")
        if h is None:
            continue
        if h in live and _k3_rows.get(h) is t:
            keep.add(h)
            continue
        d.pop("_k3_row", None)
        if _k3_rows.get(h) is t:
            del _k3_rows[h]
    for h, t in list(_k3_rows.items()):
        if h in keep:
            continue
        del _k3_rows[h]
        d = t.__dict__
        if d.get("_k3_row") == h:
            if h in live:
                _torp_hand_back(t, h)
            d.pop("_k3_row", None)
    _k3_dirty = False
    for t in torps:
        if "_k3_row" not in t.__dict__ and t not in _k3_refused:
            _torp_put(t)
    _h.combat_torp_reorder([h for h in (t.__dict__.get("_k3_row")
                                        for t in torps) if h is not None])
    return repeats


def _audit_torpedoes() -> None:
    """Every torpedo row against its Python object, and (when the table is
    not dirty) the row order against `_active`."""
    proj = sys.modules.get("engine.appc.projectiles")
    if proj is None:
        return
    torps, seen = [], set()
    for t in proj._active:
        if isinstance(t, proj.Torpedo) and id(t) not in seen:
            seen.add(id(t))
            torps.append(t)
    if not _k3_dirty and list(_h.combat_torp_handles()) != [
            t.__dict__.get("_k3_row") for t in torps]:
        _failures.append(("Torpedo", "order"))
    for t in torps:
        h = t.__dict__.get("_k3_row")
        if h is None:
            continue
        try:
            row = _h.combat_torp_dump(h)
        except ValueError:
            _failures.append(("Torpedo", "row"))
            continue
        for name, (enc, how, key) in _TORP_FIELDS.items():
            if name in _TORP_OWNED:
                continue        # the row is the only copy
            value = _torp_value(t, name)
            if value is _UNSET_FIELD:
                continue
            want = enc(t, value)    # a ref: every value encodes (-2)
            if name in row["unrepresentable"] or \
                    not _torp_matches(how, key, want, row):
                _failures.append(("Torpedo", name))
        if not _torp_visual_matches(t, row["visual"]):
            _failures.append(("Torpedo", "visual"))


# The 21-tuple's keys, in combat_torp_set_visual order (combat_torp_dump's
# "visual" dict).
_TORP_VISUAL_KEYS = (
    "core_texture", "glow_texture", "flares_texture", "core_color",
    "glow_color", "flares_color", "shell_color", "bolt_core_color",
    "core_size_a", "core_size_b", "glow_size_a", "glow_size_b", "glow_size_c",
    "num_flares", "flares_size_a", "flares_size_b", "id", "is_disruptor",
    "bolt_length", "bolt_width", "light_base")


def _torp_visual_matches(t, got) -> bool:
    """The row's visual record against the torpedo re-read now. No cached
    record (no model, or one that could not be read): the row holds none.
    A cached one the binding could not take (an int past int64): none
    either. Else every field equal, floats by hex -- so a visual changed
    after Create*Model shows here: the feed reads the record, not the
    torpedo (spec Part A)."""
    if "_vis_native" not in t.__dict__:
        return got is None
    try:
        v = _torp_visual_record(t)
        v = v[:16] + (int(t._id),) + v[16:]
    except Exception:
        return False
    if got is None:
        return not all(-2 ** 63 <= v[i] < 2 ** 63 for i in (13, 16))

    def same(a, b):
        if isinstance(a, tuple):
            return len(a) == len(b) and all(map(same, a, b))
        if type(a) is float or type(b) is float:
            return float(a).hex() == float(b).hex()
        return a == b

    return all(same(w, got[k]) for k, w in zip(_TORP_VISUAL_KEYS, v))


def _torp_matches(how, key, want, row) -> bool:
    """A pushed (not owned) field's value against its row: "f", "r" or "v".
    `_mount_key`, the one "m" field, is owned by the row (_TORP_OWNED), so
    the audit never compares it."""
    if how == "f":
        return want.hex() == float(row[key]).hex()
    if how == "r":
        return want == row[key]
    got = row[key]
    if not want[0]:
        return got is None
    return got is not None and _hexes(got) == _hexes(want[1:])


# ── Audit ────────────────────────────────────────────────────────────────────

def audit_mirror() -> None:
    """Compare every live row with its Python object; each disagreeing field
    appends (type name, field) to the failures."""
    for h, obj in row_objects():
        d = obj.__dict__
        if d.get("_nslot") != h:
            continue
        try:
            row = _h.combat_dump(h)
        except ValueError:
            continue
        name = type(obj).__name__
        expected = dict(_flags(obj, h))
        if (h >> _KIND_SHIFT) == _kind("Property"):
            expected.update(_property_values(obj))
        if ((h >> _KIND_SHIFT) == _kind("Subsystem")
                and expected["weapon_kind"] == 6):
            # Resolved afresh, NOT from the cache the push used: a stale cache
            # would otherwise agree with the stale row.
            from engine.appc import weapon_subsystems as ws
            ok, speed, life = ws.resolve_pulse_module_params(
                ws.pulse_module_script(obj))
            expected.update(module_ok=ok, launch_speed=speed, lifetime=life)
        if (h >> _KIND_SHIFT) == _kind("Property") and not _pulse_stale \
                and "_torpedo_scripts" in d:
            # As an ammo type's (below); not inside THE P6 WINDOW, where the
            # row keeps the launch it had until the next K1 entry (M8.3).
            from engine.appc import weapon_subsystems as ws
            scripts = d.get("_torpedo_scripts")
            script = scripts.get(0) if isinstance(scripts, dict) else None
            if not script:
                state, speed = ws.LAUNCH_UNRESOLVED, 0.0
            elif script in ws._tube_launch_cache:
                state, speed = ws.tube_launch_params(
                    ws._projectile_modules.get(script))
            else:
                state, speed = ws.LAUNCH_UNCACHED, 0.0
            expected.update(slot0_launch_state=state,
                            slot0_launch_speed=float(speed))
        if (h >> _KIND_SHIFT) == _kind("Ammo") and not _pulse_stale:
            # Resolved afresh from the module the cache entry was read from
            # (a stale cache entry would otherwise agree with a stale row).
            # Not inside THE P6 WINDOW (the property's note above).
            from engine.appc import weapon_subsystems as ws
            script = d.get("_script")
            if not script:
                state, speed = ws.LAUNCH_UNRESOLVED, 0.0
            elif script in ws._tube_launch_cache:
                state, speed = ws.tube_launch_params(
                    ws._projectile_modules.get(script))
            else:
                state, speed = ws.LAUNCH_UNCACHED, 0.0
            expected.update(ammo_launch_state=state,
                            ammo_launch_speed=float(speed))
        if (h >> _KIND_SHIFT) == _kind("Object") and row["py_id"] != id(obj):
            _failures.append((name, "py_id"))
        for field, v in expected.items():
            got = row[field]
            if isinstance(v, float):
                ok = v.hex() == float(got).hex()
            else:
                ok = v == got
            if not ok:
                _failures.append((name, field))
        for attr, field in _fields_of(type(obj)):
            if isinstance(field, OwnedField):
                continue        # the row is the only copy (Stage 3a)
            if attr not in d:
                continue
            value = d[attr]
            audit = getattr(field, "audit", None)   # a field of several rows
            if audit is not None:
                ok = audit(value, row)
            else:
                ok = field._matches(value, row[field._dump_key])
            if not ok:
                _failures.append((name, attr))
        if (h >> _KIND_SHIFT) == _kind("Set"):
            _audit_set(obj, row, name)
        elif (h >> _KIND_SHIFT) == _kind("Object"):
            if expected.get("is_ship_class"):
                _audit_posed(obj, row, name, expected["has_posed_parts"])
            _audit_art(obj, h, row, name)
        elif (h >> _KIND_SHIFT) == _kind("Subsystem"):
            _audit_slot(obj, row, name)
            # A pulse weapon: `_watch_checks` is owned since Stage 7b (never
            # in the dict), its mirrored charge watcher slot is.
            if "_charge_watcher" in d:
                _audit_watch_checks(obj, row, name)
            _audit_cond_watch(obj, row, name)
            if "_shield_watchers" in d:
                _audit_shield_watch(obj, row, name)
            if "_main_battery_watcher" in d:
                _audit_power_watch(obj, row, name)
    _audit_torpedoes()
    _audit_globals()
    _audit_rigs()
    if _h.combat_part_gen() != _part_gen:
        _failures.append(("globals", "part_gen"))


def _hexed(value):
    """`value` with every float as .hex() (tuples and lists alike), so a
    compare is bit-exact."""
    if isinstance(value, float):
        return value.hex()
    if isinstance(value, (tuple, list)):
        return tuple(_hexed(v) for v in value)
    if isinstance(value, dict):
        return {k: _hexed(v) for k, v in value.items()}
    return value


def _audit_art(obj, h, row, name) -> None:
    """Articulation's per-ship inputs and state (Stage 3c Tasks 11-13): the
    leaf, the severed parts, and the state. The state is owned by the row
    (OwnedPoseMap: no Python copy to compare), so only its unrepresentable
    mark is checked: no Python write can set it (the setter raises)."""
    d = obj.__dict__
    leaf = d.get("_articulation_leaf")
    if row["art_leaf"] != (leaf.lower() if isinstance(leaf, str) else None):
        _failures.append((name, "art_leaf"))
    try:
        detached = sorted({str(n) for n in (d.get("_parts_detached") or ())})
    except TypeError:
        detached = []
    if row["art_detached"] != detached:
        _failures.append((name, "art_detached"))
    if _h.combat_art_state(h)[2]:
        _failures.append((name, "art_state"))


def _audit_rigs() -> None:
    """Every snapshotted rig against the mirror's (articulated_part's
    store, pushed by value; Stage 3c Tasks 11-12): the same parts, or the
    unrepresentable mark for one push_rig could not encode, and no rig the
    store no longer holds."""
    from engine.appc import articulated_part
    store = dict(articulated_part._BY_LEAF)
    for leaf, parts in store.items():
        key = str(leaf)
        try:
            want = [_rig_entry(p) for p in parts]
        except (TypeError, ValueError, OverflowError, ZeroDivisionError):
            if not _h.combat_rig_unrepresentable(key):
                _failures.append(("rig", key))
            continue
        got = _h.combat_get_rig(key)
        if _hexed(want or None) != _hexed(got):
            _failures.append(("rig", key))
    known = {str(leaf) for leaf in store}
    for leaf in _h.combat_rig_leaves():
        if leaf not in known:
            _failures.append(("rig", leaf))


def _pose_rows(entries) -> list:
    return [(_hexes(r), _hexes(t), bool(i), bool(d))
            for r, t, i, d in entries]


def _audit_posed(ship, row, name, flag) -> None:
    """The pose table (MAP R10, from when the Python tick_ship ran: one
    that raised mid-loop left its in-place writes unpushed; the table is
    still compared against the pose state) and the mount order."""
    try:
        want = (_pose_table(ship, _pose_names(ship)) if flag else [])
    except (TypeError, ValueError, OverflowError, IndexError):
        _failures.append((name, "part_poses"))
    else:
        if _pose_rows(want) != _pose_rows(row["part_poses"]):
            _failures.append((name, "part_poses"))
    if row["mount_order"] != _mount_order(ship):
        _failures.append((name, "mount_order"))


def _audit_slot(sub, row, name) -> None:
    """A slot stamped with the current generation must name the part Python
    resolves now, as an index into the owning ship's current table. A stale
    stamp is never read, and neither is any slot of a ship whose table is
    empty (has_posed_parts 0)."""
    if row["part_gen"] != _part_gen:
        return
    ship = sub._climb_to_ship() if hasattr(type(sub), "_climb_to_ship") \
        else None
    if ship is None or _slot_of(ship) is None or not _posed_flag(ship):
        return
    leaf = _leaf_known(ship)
    if leaf is None or _part_slot(leaf, _pose_names(ship), sub) \
            != row["part_slot"]:
        _failures.append((name, "part_slot"))


def _audit_watch_checks(weapon, row, name) -> None:
    """A pulse weapon's `_watch_checks` is its charge watcher's check
    count, kept by the watcher (FloatRangeWatcher._owner): the row must hold
    the count the watcher has NOW, so a check added or removed behind the
    watcher's methods is caught, not only a missed push. A watcher the
    weapon does not own (ChargeWatcherField) holds WATCH_ALWAYS. An owned
    watcher's value is the row's `_watch_value` (Stage 3b: the row owns it),
    so the watcher must keep no `_value` of its own: one there is a shadow
    copy no read of the row sees."""
    watcher = weapon.__dict__.get("_charge_watcher")
    owned = _owns_watcher(weapon, watcher)
    if not owned:
        want = WATCH_ALWAYS
    else:
        checks = getattr(watcher, "_checks", None)
        want = len(checks) if isinstance(checks, dict) else None
    if want is None or row["_watch_checks"] != want:
        _failures.append((name, "_watch_checks"))
    # Its value, K0's WATCH old value (an unowned watcher's is never read).
    if owned and "_value" in watcher.__dict__:
        _failures.append((name, "_watch_value"))


def _audit_cond_watch(sub, row, name) -> None:
    """Each condition watcher's check count as the watcher holds it NOW: a
    check added behind its methods is caught, not only a missed push. An
    adopted watcher's value is not compared: the row owns it (Stage 3d
    spec §5, the owned fields leave the audit), so the watcher's read IS
    the row's."""
    for which, (_slot, cf, _vf) in _COND_WATCH_SLOTS.items():
        n, _v = _cond_watch_state(sub, which)
        if row[cf] != n:
            _failures.append((name, cf))


def _audit_set(pSet, row, name) -> None:
    from engine.appc import contact_index
    ships = [_list_entry(o) for o in contact_index.ships_in(pSet)]
    nebulae = [_list_entry(o) for o in contact_index.nebulae_in(pSet)]
    if row["ships"] != ships:
        _failures.append((name, "ships"))
    if row["nebulae"] != nebulae:
        _failures.append((name, "nebulae"))
    found = _resolve_frame(pSet)
    if found is None or found is _UNRESOLVABLE:
        want = (REF_NONE if found is None else REF_UNREPRESENTABLE, 0,
                _ZERO, _ZERO)
    else:
        system, prof, anchor, star = found
        ent = _profiles.get(system)
        ph = ent[1] if ent is not None and ent[0] is prof else None
        want = (ph, 1, anchor, star)
        if ph is not None:
            try:
                prow = _h.combat_dump(ph)
                rows, full = _profile_rows(prof)
            except (TypeError, ValueError, OverflowError):
                prow = None
            if prow is None or (
                    [_hexes(r) for r in prow["rows"]]
                    != [_hexes(r) for r in rows]
                    or float(prow["full_concealment"]).hex()
                    != full.hex()):
                _failures.append((name, "profile.rows"))
    # The frames table on the row (Stage 11+12 Task A3): frame_of again.
    try:
        f = _frames().frame_of(pSet)
    except Exception:  # noqa: BLE001 - the door wrote it unresolved
        want_frame = (FRAME_UNRESOLVED, _ZERO)
    else:
        want_frame = ((_h.frame_system_id(f.key[1]),
                       tuple(float(c) for c in f.anchor_gu))
                      if f.key[0] == "system" else (FRAME_OWN, _ZERO))
    if row["set_frame_sys"] != want_frame[0]:
        _failures.append((name, "set_frame_sys"))
    if _hexes(row["set_frame_anchor"]) != _hexes(want_frame[1]):
        _failures.append((name, "set_frame_anchor"))
    import App
    from engine.appc import sets as _sets
    _sets.current_manager_sync()
    member = any(s is pSet for s in App.g_kSetManager._sets.values())
    if row["set_in_manager"] != int(member):
        _failures.append((name, "set_in_manager"))
    got = (row["profile"], row["mapped"], row["anchor"], row["star"])
    if got[:2] != want[:2]:
        _failures.append((name, "profile"))
    if _hexes(got[2]) != _hexes(want[2]):
        _failures.append((name, "anchor"))
    if _hexes(got[3]) != _hexes(want[3]):
        _failures.append((name, "star"))


def _audit_globals() -> None:
    got = _h.combat_dump_globals()
    for key, v in _globals().items():
        g = got[key]
        ok = (v.hex() == float(g).hex()) if isinstance(v, float) else v == g
        if not ok:
            _failures.append(("globals", key))


def audit_failures() -> list:
    return _failures


def _describe(obj) -> str:
    get_id = getattr(type(obj), "GetObjID", None)
    tag = get_id(obj) if get_id is not None else id(obj)
    return "%s#%s" % (type(obj).__name__, tag)


def record_call_failure(fn_name, observer, target, python_answer,
                        native_answer) -> None:
    """Under audit, a dispatched call whose native answer differs from the
    Python's: (fn_name, observer, target, python, native). The objects are
    named, never held."""
    _failures.append((fn_name, _describe(observer), _describe(target),
                      python_answer, native_answer))


# ── Dispatch (engine/appc/sensor_detection.py, sensor_occlusion.py) ──────────

_object_kind = None
_App = None


def slot(obj):
    """`obj`'s Object row handle, or None: not registered (a test fake, a
    plain object, None) or a row of another kind. The caller then takes the
    Python path. A stale handle is returned; the kernel's ValueError on it
    sends the call to the Python too."""
    global _object_kind
    d = getattr(obj, "__dict__", None)
    if d is None:
        return None
    h = d.get("_nslot")
    if h is None:
        return None
    if _object_kind is None:
        _object_kind = _kind("Object")
    return h if (h >> _KIND_SHIFT) == _object_kind else None


def now() -> float:
    """The nebula drift clock, today's sensor_detection._game_time() value:
    App.g_kTimerManager.GetGameTime(), or 0.0 when that fails. The shim's
    TGTimerManager has no GetGameTime, so this is 0.0 today -- NOT the
    occlusion cache's clock (sensor_occlusion._now, the Utopia game time).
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
        d = getattr(obj, "__dict__", None)
        h = d.get("_nslot") if d is not None else None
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
            if o is None or o.__dict__.get("_nslot") != h:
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
    h = weapon.__dict__.get("_nslot")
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
    if (target is None and weapon._target is None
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
                weapon.__dict__[type(weapon)._target._keep] = target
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
        weapon._depleted = False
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
            h = ship.__dict__.get("_nslot") if hasattr(ship, "__dict__") \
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
# unrepresentable, unknown_kind, watcher -- is a counted refusal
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
    proj = _k3_proj or sys.modules.get("engine.appc.projectiles")
    if proj is None:
        from engine.appc import projectiles as proj
    active = proj._active
    redirty = False
    if type(active) is not proj._ActiveList:
        torpedo_table_mark_dirty()      # nothing keeps the rows in step,
        redirty = True                  # so K3 rebuilds them again
    repeats = 0
    if _k3_dirty:
        torpedo_table_rebuild(active)
        if _k3_dirty:
            repeats = torpedo_table_rebuild(active, dedupe=True)
            redirty = True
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
            "expected_rows": len(active) - repeats,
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
    h = _slot_of(getattr(player, "_containing_set", None))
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


def _k3_table_current() -> None:
    """Make the torpedo table hold one row per torpedo of `_active`, in list
    order, before a scan or a K3 session reads it: rebuilt when dirty, when
    `_active` is a plain list (nothing keeps its rows in step) or when the
    row count is not the list's (a repeat or a non-Torpedo entry: each
    torpedo then gets one row, at its first place, and the kernel refuses
    the entries left over, `table`)."""
    proj = _k3_proj or sys.modules.get("engine.appc.projectiles")
    if proj is None:
        return
    active = proj._active
    if type(active) is not proj._ActiveList:
        torpedo_table_mark_dirty()
    if _k3_dirty or len(_k3_rows) != len(active):
        torpedo_table_rebuild(active, dedupe=True)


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
    # the torpedo's row (and its _k3_rows entry).
    rows = _k3_rows
    expiring = [rows[h] for h in expired]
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
# (no port: the `class` refusal). Only ShipSubsystem and WeaponSystem define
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
# REFUSED CALLS, COUNTED (Stage 3d spec §4.4; our design). A refused call
# keeps its Python body, so an SDK call never becomes a silent no-op, and is
# counted by reason in damage_python_calls(): `class` (a class the chain has
# no port for),
# `unrepresentable` (a value or reference the chain cannot hold, a chain
# fallback), `reentrant` (the fast entry's
# "decide in Python" None: no plain dict, a non-int `_nslot`, the reused
# context in use; counted once, whatever those steps then decide). A call
# made before configure() raises (_require_live; configure() runs before
# the first load, Stage 7a). Every reason reads 0 in stock play.
#
# A ROW-LESS TARGET (the ship or subsystem has no row of its kind: only a
# test's forget_rows or an unregistered fake since _drop went) is a
# refusal, not a Python body (native App layer Stage 3e Task 6, spec §4;
# our design): the call does nothing, counted damage_refusals()["no_row"]
# and logged once. A None target is not row-less: it is `unrepresentable`.
#
# ROW-LESS BY DESIGN (Stage 3e final review I1; our design). A target whose
# TYPE never has an Object row (_rowless_by_design: a projectiles.Torpedo,
# mirrored by its own table, or a debris_chunk.DebrisChunk, a collision
# body that is no ObjectClass) is not a lost row: the call runs its Python
# body, as before Stage 3e, counted damage_python_calls()["by_design"]. A
# chunk struck in a collision reaches this in stock play whenever layered
# hull damage has severed a part: its Python _apply_hit presents the impact
# (HIT_PRESENT) and posts ET_WEAPON_HIT; its hull damage is a no-op
# (GetHull() is None). The test is an isinstance class fact, never a check
# for a Python override of an engine method (the Appc contract).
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
# reads see the row, so _condition_changed would compute the threshold
# from the old condition and the state machine would fall out of step. The
# drain replays the caller (the class's method, never an instance's) on
# the main thread: the native path, or its refusal and the Python body.

_dmg_counts = {"hits": 0, "conditions": 0, "damage_systems": 0,
               "fallbacks": 0}
_dmg_python = {"class": 0, "unrepresentable": 0, "reentrant": 0,
               "off_main": 0, "by_design": 0}
_dmg_refusals = {"no_row": 0}


def damage_python_calls() -> dict:
    """Since the last reset(): the non-kernel damage calls that did not take
    the native chain directly, by reason (REFUSED CALLS, COUNTED). A
    `class` or `unrepresentable` call ran its Python body; a
    `reentrant` one went to the Python steps (_set_condition_py,
    _damage_system_py), which may still finish natively; an `off_main` one
    was deferred to the drain (OFF THE MAIN THREAD), and its Python body
    did not run on the thread; a `by_design` one ran its Python body on a
    target whose type has no row (ROW-LESS BY DESIGN: a severed hull
    chunk's collision hit reaches it in stock play). A call before
    configure() is not counted."""
    return dict(_dmg_python)


def damage_refusals() -> dict:
    """Since the last reset(): the non-kernel damage calls refused with no
    Python body (A ROW-LESS TARGET), by reason, every reason present:
    {"no_row": calls on a ship or subsystem with no row}. 0 in stock."""
    return dict(_dmg_refusals)


_rowless_classes = [None]


def _rowless_by_design(obj) -> bool:
    """`obj`'s TYPE has no Object row by design (ROW-LESS BY DESIGN): a
    projectiles.Torpedo or a debris_chunk.DebrisChunk (or a subclass). The
    one place that names them; an isinstance class fact (the Appc
    contract: never a Python-override check)."""
    classes = _rowless_classes[0]
    if classes is None:
        from engine.appc.debris_chunk import DebrisChunk
        from engine.appc.projectiles import Torpedo
        classes = _rowless_classes[0] = (Torpedo, DebrisChunk)
    return isinstance(obj, classes)


def _dmg_no_row(what: str, *targets) -> bool:
    """A ROW-LESS TARGET: count it, say so once; True, so the caller runs
    no Python body (the call does nothing). When one of `targets` is
    ROW-LESS BY DESIGN the call is counted `by_design` instead, False: the
    caller runs its Python body."""
    if any(_rowless_by_design(t) for t in targets):
        return _dmg_refused("by_design")
    _dmg_refusals["no_row"] += 1
    _log_once(("dmg-no-row", what),
              "damage: refused a %s on an object with no mirror row "
              "(damage_refusals no_row): it does nothing" % what)
    return True


def _dmg_refused(reason: str, what: str = "call", *targets) -> bool:
    """Count a refused call under `reason` (and the aggregate `fallbacks`);
    False, for the caller to run its Python body. `no_row` is A ROW-LESS
    TARGET instead (True: nothing runs), unless one of `targets` is
    ROW-LESS BY DESIGN (_dmg_no_row)."""
    if reason == "no_row":
        return _dmg_no_row(what, *targets)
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
    whole (the native hit, or its refusal and the Python body)."""
    from engine.appc import combat
    args, kwargs = arg
    combat.apply_hit(*args, **kwargs)


def _replay_set_condition(sub, arg) -> None:
    """The drain's replay of an off-main condition write: the caller's body,
    ShipSubsystem._set_condition (the class's, never an instance's)."""
    from engine.appc.subsystems import ShipSubsystem
    ShipSubsystem._set_condition(sub, *arg)


def _replay_damage_system(sub, arg) -> None:
    """The drain's replay of an off-main DamageSystem: the caller,
    DamageableObject.DamageSystem (the class's)."""
    from engine.appc.objects import DamageableObject
    ship, amount, source = arg
    DamageableObject.DamageSystem(ship, sub, amount, source)


def _replay_set_max_condition(sub, value) -> None:
    """The drain's replay of an off-main SetMaxCondition: the caller,
    ShipSubsystem.SetMaxCondition (the class's)."""
    from engine.appc.subsystems import ShipSubsystem
    ShipSubsystem.SetMaxCondition(sub, value)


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
    """combat._apply_hit natively (its arguments; True: done). The values
    the native hit takes as given are computed here exactly as the
    reference computes them: R_hit (weapon_splash_radius, the splash_radius
    override), the player, the cheats, each operand's float()/bool().

    A call before configure() raises (_require_live; configure() runs
    before the first load, Stage 7a): no Python body stands in (our
    design; the same for set_condition, damage_system and
    set_max_condition)."""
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
        return _dmg_refused("unrepresentable")
    # No instance attribute is looked for (spec Part A): the binding hands
    # back a ship the mirror cannot name whole (dmg_target_representable).
    ship_h = _dmg_handle(ship, "Object")
    if ship_h is None:
        return _dmg_no_row("hit", ship)
    if ship_h == REF_NONE:
        return _dmg_refused("unrepresentable")      # the reference raises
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
    player_h = _dmg_handle(player, "Object")
    source_h = _dmg_handle(source, "Object")
    if source_h is None:
        source_h = REF_UNREPRESENTABLE      # never the player's
    try:
        r_hit = combat.weapon_splash_radius(hardpoint_weapon,
                                            payload_template)
        if splash_radius is not None:
            r_hit = float(splash_radius)
        args = (
            ship_h, source, source_h, float(damage), _dmg_point(hit_point),
            _dmg_point(normal), float(r_hit), bool(damage_hull),
            bool(bypass_shields), _dmg_point(shield_point),
            shield_point is not None and shield_point is hit_point,
            _dmg_point(hit_tangent),
            None if decal_radius is None else float(decal_radius),
            float(decal_dent), bool(single_impact),
            None if shield_radius is None else float(shield_radius),
            _effect_queue._HIT_WEAPON_CODES.get(weapon_type,
                                                _effect_queue.HIT_WEAPON_NONE),
            int(combat._WEAPON_TYPE_IDS.get(
                weapon_type, _effect_queue.WEAPON_HIT_NON_WEAPON)),
            ship_instances is not None)
    except (TypeError, ValueError, AttributeError, OverflowError):
        return _dmg_refused("unrepresentable")     # the reference raises it
    if player_h is None:
        return _dmg_refused("unrepresentable")
    done = _dmg_call(_h.combat_apply_hit, *args, player_h,
                     bool(cheats.god_mode_active()),
                     bool(cheats.double_player_weapons_active()),
                     bool(cheats.disable_npc_shields_active()))
    if done is True:
        _dmg_counts["hits"] += 1
        return True
    return _dmg_refused(done)


_dmg_ship_subsystem = [None]


def _ship_subsystem_class():
    """subsystems.ShipSubsystem, imported once (register's Subsystem-row
    check and the DamageSystem entry's isinstance)."""
    cls = _dmg_ship_subsystem[0]
    if cls is None:
        from engine.appc.subsystems import ShipSubsystem
        cls = _dmg_ship_subsystem[0] = ShipSubsystem
    return cls


def set_condition(sub, value, killer=None, ship=None) -> bool:
    """ShipSubsystem._set_condition natively (True: done): the binding's
    one-call path (THE FAST DAMAGE ENTRIES), its refusal counted by the
    reason it answers; else -- None: a case it does not decide, counted
    `reentrant` -- _set_condition_py, the same steps in Python. Raises
    before configure() (apply_hit); deferred off the main thread (OFF THE
    MAIN THREAD)."""
    _require_live()
    if _off_main():
        return _dmg_defer(sub, _replay_set_condition, (value, killer, ship))
    done = _h.combat_dmg_set_condition(sub, value, killer, ship,
                                       _dmg_context())
    if done is True:
        _dmg_counts["conditions"] += 1
        return True
    if done is None:
        _dmg_python["reentrant"] += 1
        return _set_condition_py(sub, value, killer, ship)
    return _dmg_refused(done, "condition write", ship)


def _set_condition_py(sub, value, killer=None, ship=None) -> bool:
    """set_condition's steps in Python (the call is counted `reentrant`
    already: a refusal here adds to `fallbacks` only; a row-less target
    is A ROW-LESS TARGET)."""
    sub_h = _dmg_handle(sub, "Subsystem")
    ship_h = _dmg_handle(ship, "Object")
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        _dmg_counts["fallbacks"] += 1
        return False                # the reference raises it
    if sub_h is None or ship_h is None:
        return _dmg_no_row("condition write", ship)
    if sub_h == REF_NONE:
        _dmg_counts["fallbacks"] += 1
        return False
    done = _dmg_call(_h.combat_set_condition, sub_h, v, _dmg_held(killer),
                     ship_h, killer)
    _dmg_counts["conditions" if done else "fallbacks"] += 1
    return done


def damage_system(ship, sub, amount: float, source=None) -> bool:
    """DamageableObject.DamageSystem natively, past its None and `amt <= 0`
    returns (`amount` already float()); True: done. The binding's one-call
    path, else (None) _damage_system_py. Raises before configure()
    (apply_hit); deferred off the main thread (OFF THE MAIN THREAD)."""
    _require_live()
    if _off_main():
        return _dmg_defer(sub, _replay_damage_system, (ship, amount, source))
    cls = _ship_subsystem_class()
    done = _h.combat_dmg_damage_system(ship, sub, amount, source,
                                       _dmg_context(), cls)
    if done is True:
        _dmg_counts["damage_systems"] += 1
        return True
    if done is None:
        _dmg_python["reentrant"] += 1
        return _damage_system_py(ship, sub, amount, source)
    return _dmg_refused(done, "DamageSystem", ship)


def _damage_system_py(ship, sub, amount: float, source=None) -> bool:
    """damage_system's steps in Python (counted `reentrant` already, as
    _set_condition_py)."""
    from engine.appc.subsystems import ShipSubsystem
    if not isinstance(sub, ShipSubsystem):
        _dmg_counts["fallbacks"] += 1
        return False
    ship_h = _dmg_handle(ship, "Object")
    sub_h = _dmg_handle(sub, "Subsystem")
    if ship_h is None or sub_h is None:
        return _dmg_no_row("DamageSystem", ship)
    if ship_h == REF_NONE:
        _dmg_counts["fallbacks"] += 1
        return False
    done = _dmg_call(_h.combat_damage_system, ship_h, sub_h, amount,
                     _dmg_held(source), source)
    _dmg_counts["damage_systems" if done else "fallbacks"] += 1
    return done


def set_max_condition(sub, value) -> bool:
    """ShipSubsystem.SetMaxCondition natively (Stage 3d spec §3.4; True:
    done): the condition seeded when at max, the max written, then the
    condition chain's _condition_changed (its COND_WATCH / SUBSYS_EVENT
    queued), in one binding call (THE FAST DAMAGE ENTRIES). A refusal is
    counted by its reason; None (a case the binding does not decide) is
    counted `reentrant`; either way the caller runs its Python body (A
    ROW-LESS TARGET excepted: nothing runs). Not
    counted in damage_counts(). Raises before configure() (apply_hit);
    deferred off the main thread (OFF THE MAIN THREAD)."""
    _require_live()
    if _off_main():
        return _dmg_defer(sub, _replay_set_max_condition, value)
    done = _h.combat_dmg_set_max_condition(sub, value, _dmg_context())
    if done is True:
        return True
    return _dmg_refused("reentrant" if done is None else done,
                        "SetMaxCondition")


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
