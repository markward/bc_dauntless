"""The frozen oracles only ever leave: a shrink-only list.

C runtime phase 2 hygiene, Task 2 (plan
docs/superpowers/plans/2026-11-27-c-runtime-p2-hygiene.md): every frozen
Python oracle becomes a recorded vector (tests/helpers/contract_vectors.py
``oracle_case``) and is then deleted. `_ORACLES_LEFT` names the ones still
on disk. A slice that retires one removes its name here; nothing is ever
added (a new frozen copy of moved engine logic is a recorded vector from the
start). Slice 2.14 empties the set.

An oracle file is a ``tests/`` or ``tools/`` module named ``oracle_*.py``
or ``*_oracle.py`` (test files excepted), or one of `_NAMED_ORACLES`.
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]

#: Oracles whose file name does not say so.
_NAMED_ORACLES = frozenset({"tests/helpers/k1_reference.py"})

#: Every frozen oracle still on disk (49 at slice 2.0's HEAD f0759a835: 32
#: ``oracle_*.py``, 16 ``*_oracle.py`` and k1_reference.py). Shrink only.
_ORACLES_LEFT = frozenset({
    "tests/helpers/beam_blockers_oracle.py",
    "tests/helpers/cloak_warp_oracle.py",
    "tests/helpers/debris_spawn_oracle.py",
    "tests/helpers/event_bus_oracle.py",
    "tests/helpers/fire_glue_oracle.py",
    "tests/helpers/impulse_oracle.py",
    "tests/helpers/k1_reference.py",
    "tests/helpers/method_flag_oracle.py",
    "tests/helpers/nebula_radiation_oracle.py",
    "tests/helpers/oracle_app_getters.py",
    "tests/helpers/oracle_apply_hit.py",
    "tests/helpers/oracle_articulation.py",
    "tests/helpers/oracle_bodies.py",
    "tests/helpers/oracle_class_facts.py",
    "tests/helpers/oracle_collisions.py",
    "tests/helpers/oracle_death.py",
    "tests/helpers/oracle_globals.py",
    "tests/helpers/oracle_host_walks.py",
    "tests/helpers/oracle_incoming.py",
    "tests/helpers/oracle_k0.py",
    "tests/helpers/oracle_k1_glue.py",
    "tests/helpers/oracle_k2.py",
    "tests/helpers/oracle_k3.py",
    "tests/helpers/oracle_k4.py",
    "tests/helpers/oracle_motion.py",
    "tests/helpers/oracle_part_pose.py",
    "tests/helpers/oracle_part_slots.py",
    "tests/helpers/oracle_perception.py",
    "tests/helpers/oracle_push_all.py",
    "tests/helpers/oracle_rocks.py",
    "tests/helpers/oracle_sdk_routes.py",
    "tests/helpers/oracle_sensor_bands.py",
    "tests/helpers/oracle_sensor_contacts.py",
    "tests/helpers/oracle_sensor_detection.py",
    "tests/helpers/oracle_sensor_occlusion.py",
    "tests/helpers/oracle_slot_getters.py",
    "tests/helpers/oracle_strip_geometry.py",
    "tests/helpers/oracle_subsystem_mount.py",
    "tests/helpers/oracle_target_dead.py",
    "tests/helpers/oracle_torpedo_visual.py",
    "tests/helpers/oracle_weapon_geometry.py",
    "tests/helpers/preprocessor_glue_oracle.py",
    "tests/helpers/proximity_oracle.py",
    "tests/helpers/rock_breakup_oracle.py",
    "tests/helpers/rock_death_oracle.py",
    "tests/helpers/ship_motion_oracle.py",
    "tests/helpers/start_firing_oracle.py",
    "tests/helpers/transform_buffer_oracle.py",
    "tests/helpers/warp_path_oracle.py",
})


def _oracle_files():
    found = set()
    for top in ("tests", "tools"):
        for p in (ROOT / top).rglob("*.py"):
            n = p.name
            if n.startswith("test_"):
                continue
            if n.startswith("oracle_") or n.endswith("_oracle.py"):
                found.add(p.relative_to(ROOT).as_posix())
    for rel in _NAMED_ORACLES:
        if (ROOT / rel).is_file():
            found.add(rel)
    return found


def test_no_new_frozen_oracle():
    new = sorted(_oracle_files() - _ORACLES_LEFT)
    assert not new, ("a frozen oracle not in _ORACLES_LEFT (the list only "
                     "shrinks: record a vector instead): %s" % new)


def test_no_stale_entry():
    gone = sorted(_ORACLES_LEFT - _oracle_files())
    assert not gone, ("retired oracles still listed in _ORACLES_LEFT "
                      "(remove them): %s" % gone)


#: The list's ceiling: it only goes down (a retiring slice lowers it).
_CEILING = 49


def test_the_list_only_shrinks():
    assert len(_ORACLES_LEFT) <= _CEILING, (
        "_ORACLES_LEFT grew past its ceiling: an oracle is never added")
    assert _NAMED_ORACLES <= _ORACLES_LEFT


#: Python copies of moved logic that left engine/ (slice 2.0: the mount
#: transform, now only tests/helpers/oracle_subsystem_mount.py and C
#: weapon_geometry.cc; the avoid phase, A41, now only aitree.cc): no module
#: under engine/ may define them again.
_ENGINE_COPIES = frozenset({"target_offset_world", "body_point_world",
                            "_is_own_mount", "_phase_key", "_phase_factor"})


def _defined_names(tree):
    import ast
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            yield node.lineno, node.name
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = (node.targets if isinstance(node, ast.Assign)
                       else [node.target])
            for t in targets:
                for n in ast.walk(t):
                    if isinstance(n, ast.Name):
                        yield node.lineno, n.id
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                yield node.lineno, a.asname or a.name


def test_engine_defines_no_moved_python_copy():
    import ast
    bad = []
    for path in sorted((ROOT / "engine").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for line, name in _defined_names(tree):
            if name in _ENGINE_COPIES:
                bad.append("%s:%d %s" % (path.relative_to(ROOT), line, name))
    assert not bad, "a Python copy of moved logic in engine/:\n" + "\n".join(bad)
